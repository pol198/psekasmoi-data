"""Κατεβάζει από το 1click.minagric.gr τη βάση φυτοπροστατευτικών (dbSYSPEST.zip) και τον
κατάλογο υπουργικών αποφάσεων μετά την 1/1/2016 (xls). Η σελίδα είναι εφαρμογή ZK:
«πατάμε» τα κουμπιά όπως ο browser και παίρνουμε το αρχείο.

Ασφάλεια: κατεβάζουμε ΜΟΝΟ από https://1click.minagric.gr και με όριο μεγέθους."""
import json, re, sys, os, zipfile, io
from urllib.parse import urljoin, urlparse
import requests

HOST = "1click.minagric.gr"
BASE = "https://" + HOST
PAGE = BASE + "/oneClickUI/frmFytoPro.zul"
UA = {"User-Agent": "Mozilla/5.0 (psekasmoi-data updater; +https://github.com)"}
MAX_PAGE = 20 * 1024 * 1024        # σελίδες/απαντήσεις ZK
MAX_FILE = 300 * 1024 * 1024       # αρχεία (zip / xls)
MAX_UNZIP = 500 * 1024 * 1024      # .mdb μέσα στο zip


def safe_url(u):
    """Δέχεται μόνο διευθύνσεις του ίδιου site με https."""
    full = urljoin(BASE + "/", u)
    p = urlparse(full)
    if p.scheme != "https" or p.hostname != HOST or p.port not in (None, 443):
        return None
    return full


def zk_click(s, html, comp_id, sid):
    m = re.search(r"dt:'([^']+)'", html)
    if not m:
        raise RuntimeError("Δεν βρέθηκε το dtid στη σελίδα")
    dt = m.group(1)
    m = re.search(r"\['[\w.]+','(\w+)',\{id:'" + re.escape(comp_id) + "'", html)
    if not m:
        raise RuntimeError("Δεν βρέθηκε το κουμπί " + comp_id + " στη σελίδα")
    body = {"dtid": dt, "cmd_0": "onClick", "uuid_0": m.group(1),
            "data_0": json.dumps({"pageX": 300, "pageY": 300, "which": 1, "x": 10, "y": 5})}
    r = s.post(BASE + "/oneClickUI/zkau", data=body, timeout=120, allow_redirects=False,
               headers=dict(UA, **{"ZK-SID": str(sid), "Referer": PAGE,
                                   "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"}))
    r.raise_for_status()
    txt = r.text[:MAX_PAGE].replace("\\/", "/")  # η απάντηση έχει τα / ως \/
    urls = re.findall(r'"(/oneClickUI/[^"]+|https?://[^"]+)"', txt)
    urls = [u for u in urls if not u.endswith((".js", ".css", ".wpd", ".png", ".gif"))]
    good = []
    for u in urls:
        su = safe_url(u)
        if su:
            good.append(su)
        else:
            print("Προειδοποίηση: αγνοήθηκε διεύθυνση εκτός " + HOST + ":", u[:120])
    if not good:
        raise RuntimeError("Το κουμπί " + comp_id + " δεν έδωσε αρχείο: " + r.text[:300])
    return good


def get(s, url, limit=MAX_FILE):
    su = safe_url(url)
    if not su:
        raise RuntimeError("Μη επιτρεπτή διεύθυνση: " + str(url)[:120])
    r = s.get(su, timeout=600, stream=True, allow_redirects=False, headers=dict(UA, Referer=PAGE))
    # ακολουθούμε ανακατευθύνσεις μόνο μέσα στο ίδιο site
    hops = 0
    while r.is_redirect and hops < 5:
        nxt = safe_url(urljoin(su, r.headers.get("Location", "")))
        r.close()
        if not nxt:
            raise RuntimeError("Ανακατεύθυνση εκτός " + HOST)
        su = nxt
        r = s.get(su, timeout=600, stream=True, allow_redirects=False, headers=dict(UA, Referer=PAGE))
        hops += 1
    r.raise_for_status()
    buf = io.BytesIO()
    for chunk in r.iter_content(1024 * 1024):
        buf.write(chunk)
        if buf.tell() > limit:
            r.close()
            raise RuntimeError("Πολύ μεγάλο αρχείο από " + su)
    return buf.getvalue()


def get_text(s, url):
    return get(s, url, MAX_PAGE).decode("utf-8", "replace")


def main(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    s = requests.Session()
    html = get_text(s, PAGE)
    m = re.search(r"ανανέωση της βάσης δεδομένων στις\s*:\s*(\d{1,2})/(\d{1,2})/(\d{4})", html)
    site_date = "%s-%02d-%02d" % (m.group(3), int(m.group(2)), int(m.group(1))) if m else ""

    # 1) Βάση δεδομένων (zip με .mdb)
    mdb_path = None
    for url in zk_click(s, html, "down2", 1):
        data = get(s, url)
        if data[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = [i for i in z.infolist() if i.filename.lower().endswith((".mdb", ".accdb"))]
                if infos:
                    if infos[0].file_size > MAX_UNZIP:
                        raise RuntimeError("Το .mdb μέσα στο zip είναι υπερβολικά μεγάλο")
                    mdb_path = os.path.join(out_dir, "syspest.mdb")
                    with z.open(infos[0]) as src, open(mdb_path, "wb") as dst:
                        total = 0
                        while True:
                            b = src.read(1024 * 1024)
                            if not b:
                                break
                            total += len(b)
                            if total > MAX_UNZIP:
                                raise RuntimeError("Το .mdb μέσα στο zip είναι υπερβολικά μεγάλο")
                            dst.write(b)
                    break
        elif data[:4] == b"\x00\x01\x00\x00":
            mdb_path = os.path.join(out_dir, "syspest.mdb")
            with open(mdb_path, "wb") as f:
                f.write(data)
            break
    if not mdb_path:
        raise RuntimeError("Δεν κατέβηκε η βάση .mdb")

    # 2) Κατάλογος αποφάσεων (προαιρετικό: αν αποτύχει, κρατάμε τα προηγούμενα νέα)
    list_path = ""
    try:
        html = get_text(s, PAGE)
        for url in zk_click(s, html, "fytoProAfter", 1):
            data = get(s, url)
            if data[:4] == b"\xd0\xcf\x11\xe0" or data[:2] == b"PK":
                ext = ".xls" if data[:4] == b"\xd0\xcf\x11\xe0" else ".xlsx"
                list_path = os.path.join(out_dir, "LIST-TKINISI-DATE" + ext)
                with open(list_path, "wb") as f:
                    f.write(data)
                break
    except Exception as e:
        print("Προειδοποίηση: δεν κατέβηκε ο κατάλογος αποφάσεων:", e)

    print("mdb:", mdb_path, os.path.getsize(mdb_path), "bytes")
    print("list:", list_path or "(όχι)")
    print("ημερομηνία βάσης στο site:", site_date or "(δεν βρέθηκε)")
    return mdb_path, list_path, site_date


if __name__ == "__main__":
    print(main(sys.argv[1] if len(sys.argv) > 1 else "work"))
