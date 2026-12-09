#!/usr/bin/env python3
"""Dla inwestycji, których plik cenowy zawiera cały budynek (także sprzedane lokale),
pobiera liczbę lokali dostępnych ze strony portalu i dopisuje do data/external/<id>.json."""
import json, re, urllib.request, datetime as dt
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config" / "investments.json").read_text("utf-8"))
OUT = ROOT / "data" / "external"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "pl-PL,pl;q=0.9", "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "ignore")

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    today = dt.date.today().isoformat()
    for inv in CFG["investments"]:
        ext = inv.get("external")
        if not ext: continue
        f = OUT / f"{inv['id']}.json"
        series = json.loads(f.read_text("utf-8")) if f.exists() else {}
        val, src = None, None
        for url in ext["urls"]:
            try:
                html = re.sub(r"<[^>]+>", " ", get(url)); html = re.sub(r"\s+", " ", html)
            except Exception as e:
                print(inv["id"], "BŁĄD", url, repr(e)[:80]); continue
            for pat in ext["patterns"]:
                m = re.search(pat, html, re.I)
                if m: val, src = int(m.group(1)), url; break
            if val is not None: break
            print(inv["id"], "brak dopasowania na", url, "| fragment:", html[:200])
        if val is not None:
            series[today] = val
            f.write_text(json.dumps(series, ensure_ascii=False, indent=0), "utf-8")
            print(inv["id"], "dostępne wg portalu:", val, src)

if __name__ == "__main__":
    main()
