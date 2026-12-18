"""Εβδομαδιαία ενημέρωση: παίρνει τα αρχεία (από τον φάκελο incoming/ ή από το minagric),
φτιάχνει ppp-db.json / ppp-meta.json και τα γράφει στη ρίζα μόνο αν άλλαξε κάτι.

Έλεγχοι ασφαλείας (Δεκ. 2026):
- ημερομηνίες στο μέλλον (π.χ. τυπογραφικό «2028» του ΥΠΑΑΤ) δεν περνάνε,
- σύνδεσμοι αποφάσεων μόνο https,
- δεν δημοσιεύει αν λείπουν πολλά σκευάσματα / καλλιέργειες (χαλασμένο αρχείο).
"""
import glob, json, os, re, subprocess, sys, datetime, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(ROOT, "work")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

MAX_MDB = 500_000_000   # όριο μεγέθους αρχείου μέσα στο zip
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def from_incoming():
    inc = os.path.join(ROOT, "incoming")
    mdbs = glob.glob(os.path.join(inc, "*.mdb"))
    for z in glob.glob(os.path.join(inc, "*.zip")):
        with zipfile.ZipFile(z) as zf:
            for n in zf.namelist():
                if n.lower().endswith(".mdb"):
                    if zf.getinfo(n).file_size > MAX_MDB:
                        raise SystemExit("Πολύ μεγάλο αρχείο μέσα στο zip: " + n)
                    os.makedirs(WORK, exist_ok=True)
                    p = os.path.join(WORK, "incoming.mdb")
                    with open(p, "wb") as f:
                        f.write(zf.read(n))
                    mdbs.append(p)
    lists = [p for p in glob.glob(os.path.join(inc, "*"))
             if "TKINISI" in os.path.basename(p).upper()
             and "BIOCIDES" not in os.path.basename(p).upper()
             and p.lower().endswith((".xls", ".xlsx"))]
    if not mdbs:
        return None
    print("Χρήση αρχείων από τον φάκελο incoming/")
    return mdbs[0], (lists[0] if lists else ""), ""


def cleanup_incoming():
    for p in glob.glob(os.path.join(ROOT, "incoming", "*")):
        if os.path.basename(p) != "ΔΙΑΒΑΣΕ-ΜΕ.md":
            os.remove(p)


def drop_future_rows(lst):
    """Βγάζει από τον κατάλογο αποφάσεων γραμμές με ημερομηνία στο μέλλον (τυπογραφικά λάθη),
    ώστε το build.py να μη «κολλήσει» τα νέα και την ημερομηνία ενημέρωσης (π.χ. 2028)."""
    if not lst or not os.path.exists(lst):
        return lst
    try:
        import pandas as pd
        df = pd.read_excel(lst, header=0)
        dates = pd.to_datetime(df.iloc[:, 0], errors="coerce")
        limit = pd.Timestamp(datetime.date.today() + datetime.timedelta(days=2))
        bad = dates > limit
        if not bad.any():
            return lst
        for _, r in df[bad].iterrows():
            print("Προειδοποίηση: γραμμή με ημερομηνία στο μέλλον αφαιρέθηκε:", r.iloc[0], str(r.iloc[4])[:60] if len(r) > 4 else "")
        out = os.path.join(WORK, "LIST-TKINISI-clean.xlsx")
        df[~bad].to_excel(out, index=False)
        return out
    except Exception as e:
        print("Προειδοποίηση: δεν έγινε ο έλεγχος ημερομηνιών στον κατάλογο:", e)
        return lst


def sanitize(new, today):
    """Καθαρίζει ό,τι πάει στα κινητά: ημερομηνίες στο μέλλον, μη https σύνδεσμοι, παράξενες τιμές."""
    limit = (today + datetime.timedelta(days=2)).isoformat()
    news = []
    for n in new.get("news") or []:
        if not (isinstance(n, list) and len(n) >= 4):
            continue
        d, kod, subj, link = str(n[0]), str(n[1]), str(n[2]), str(n[3] or "")
        if not DATE_RE.match(d):
            continue
        if d > limit:
            print("Προειδοποίηση: απόφαση με ημερομηνία στο μέλλον αγνοήθηκε:", d, subj[:60])
            continue
        if not re.match(r"^https://", link, re.I):
            link = ""
        news.append([d, kod[:20], subj[:500], link[:500]])
    new["news"] = news
    upd = str(new.get("updated") or "")
    if not DATE_RE.match(upd) or upd > today.isoformat():
        upd = today.isoformat()
    new["updated"] = upd
    return new


def main():
    try:
        run()
    finally:
        cleanup_incoming()


def run():
    os.makedirs(WORK, exist_ok=True)
    src = from_incoming()
    if not src:
        import fetch
        src = fetch.main(WORK)
    mdb, lst, site_date = src
    lst = drop_future_rows(lst)
    if site_date and site_date > (datetime.date.today() + datetime.timedelta(days=2)).isoformat():
        site_date = ""
    out = os.path.join(WORK, "out")
    os.makedirs(out, exist_ok=True)
    subprocess.check_call([sys.executable, os.path.join(HERE, "build.py"), mdb, lst, out, site_date])
    with open(os.path.join(out, "ppp-db.json"), encoding="utf-8") as f:
        new = json.load(f)
    old_p = os.path.join(ROOT, "ppp-db.json")
    old = None
    if os.path.exists(old_p):
        with open(old_p, encoding="utf-8") as f:
            old = json.load(f)

    today = datetime.date.today()
    new = sanitize(new, today)

    # Έλεγχοι ότι το αρχείο δεν είναι χαλασμένο (αλλιώς τα κινητά θα έπαιρναν μισά στοιχεία)
    if len(new["products"]) < 500:
        raise SystemExit("Πολύ λίγα σκευάσματα (%d): κάτι πήγε στραβά, δεν ενημερώνω." % len(new["products"]))
    if len(new.get("crops") or []) <= 100:
        raise SystemExit("Πολύ λίγες καλλιέργειες (%d): δεν ενημερώνω." % len(new.get("crops") or []))
    if old and len(new["products"]) < 0.8 * len(old.get("products") or []):
        raise SystemExit("Τα σκευάσματα έπεσαν από %d σε %d (πάνω από 20%%): δεν ενημερώνω." % (len(old["products"]), len(new["products"])))

    if old and not new["news"] and old.get("news"):
        new["news"] = old["news"]  # δεν κατέβηκε ο κατάλογος: κρατάμε τα προηγούμενα νέα
    if old:
        a = dict(new); b = dict(old)
        a.pop("updated", None); b.pop("updated", None)
        if a == b:
            print("Καμία αλλαγή από την προηγούμενη ενημέρωση (%s)." % old["updated"])
            return
        old_upd = str(old.get("updated") or "")
        if DATE_RE.match(old_upd) and old_upd <= today.isoformat() and new["updated"] <= old_upd:
            new["updated"] = today.isoformat()  # νέο περιεχόμενο: νεότερη ημερομηνία για να το πάρουν τα κινητά

    s = json.dumps(new, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(ROOT, "ppp-db.json"), "w", encoding="utf-8") as f:
        f.write(s)
    meta = {"updated": new["updated"], "products": len(new["products"]), "news": len(new["news"]), "bytes": len(s.encode())}
    with open(os.path.join(ROOT, "ppp-meta.json"), "w", encoding="utf-8") as f:
        f.write(json.dumps(meta, ensure_ascii=False))
    print("Ενημερώθηκε:", meta)


if __name__ == "__main__":
    main()
