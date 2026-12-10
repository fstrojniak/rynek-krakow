#!/usr/bin/env python3
"""Import wewnętrznych wykazów umów (xls) do data/internal/own_sales.json — bez danych osobowych.
Użycie: python scripts/import_own.py <katalog_z_plikami>   (przeszukuje rekurencyjnie *.xls)
Pliki rozpoznawane po ścieżce: SOŁTYSOWSKA -> nowopark, DĄBSKA -> nowe-dabie; 'rezerwac' w nazwie/ścieżce -> rezerwacje, inaczej umowy deweloperskie.
Przy kilku plikach tego samego typu wybierany jest ten z najnowszą datą modyfikacji i kolumną daty umowy."""
import json, re, sys, glob, os
from datetime import date, timedelta
from pathlib import Path
import xlrd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "internal" / "own_sales.json"

def norm(s): return re.sub(r"\s+", " ", str(s).replace("\n", " ")).strip().lower()

def serial(v):
    if isinstance(v, (int, float)) and 40000 < v < 60000:
        return date(1899, 12, 30) + timedelta(days=int(v))
    return None

def parse(path, today):
    wb = xlrd.open_workbook(path)
    sh = wb.sheet_by_index(0)
    hdr = None
    for r in range(min(sh.nrows, 8)):
        if norm(sh.cell_value(r, 0)).startswith("lp"): hdr = r; break
    if hdr is None: return [], ["brak nagłówka"]
    names = [norm(c) for c in sh.row_values(hdr)]
    def col(*pats):
        for i, n in enumerate(names):
            if all(p in n for p in pats): return i
    ca = col("pow"); cp = col("zł/m2"); cd = col("data")
    rows, warns = [], []
    for r in range(hdr + 1, sh.nrows):
        v = sh.row_values(r)
        lp, a, p = v[0], v[ca], v[cp]
        if not (isinstance(lp, (int, float)) and isinstance(a, (int, float)) and isinstance(p, (int, float)) and a > 0 and p > 1000): continue
        d = serial(v[cd]) if cd is not None else None
        if d and d > today + timedelta(days=1):
            fixed = date(d.year - 1, d.month, d.day)
            if fixed <= today:
                warns.append(f"data {d} z przyszłości poprawiona na {fixed} (wiersz lp {int(lp)})"); d = fixed
        rows.append([round(a, 2), round(p), d.isoformat() if d else None])
    return rows, warns

def main(root):
    today = date.today()
    files = [f for f in glob.glob(os.path.join(root, "**", "*.xls"), recursive=True)]
    pick = {}
    for f in files:
        low = f.lower()
        inv = "nowopark" if "ołtysowsk" in low or "oltysowsk" in low else ("nowe-dabie" if "dąbsk" in low or "dabsk" in low else None)
        if not inv or "wykaz" not in low: continue
        kind = "reservations" if "rezerwac" in low else "contracts"
        pick.setdefault((inv, kind), []).append(f)
    old = json.loads(OUT.read_text("utf-8")) if OUT.exists() else {}
    out = {k: v for k, v in old.items() if isinstance(v, dict)}
    meta = {}
    for (inv, kind), fl in pick.items():
        best = None
        for f in fl:
            rows, w = parse(f, today)
            score = (sum(1 for r in rows if r[2]), os.path.getmtime(f))
            if best is None or score > best[0]: best = (score, f, rows, w)
        _, f, rows, w = best
        out.setdefault(inv, {"pum": old.get(inv, {}).get("pum")})[kind] = rows
        meta[f"{inv}/{kind}"] = {"plik": os.path.basename(f), "n": len(rows), "ostrzeżenia": w}
        print(inv, kind, os.path.basename(f), len(rows), w)
    for inv in out:
        out[inv].setdefault("contracts", []); out[inv].setdefault("reservations", [])
    out["as_of"] = today.isoformat()
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), "utf-8")

if __name__ == "__main__":
    main(sys.argv[1])
