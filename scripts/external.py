#!/usr/bin/env python3
"""Drugie źródło danych: liczba lokali dostępnych wg portali (rynekpierwotny.pl, strona Skanski).
 - `external`: dla inwestycji, których plik cenowy zawiera cały budynek – wartość z portalu JEST dostępnością
   (zapis do data/external/<id>.json).
 - `verify`: dla pozostałych – niezależna kontrola liczby lokali z pliku (zapis do data/verify/<id>.json).
   Zapisujemy też odczyt każdego adresu osobno, żeby było widać skąd wzięła się suma."""
import json, re, urllib.request, datetime as dt
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config" / "investments.json").read_text("utf-8"))
OUT = ROOT / "data" / "external"
VER = ROOT / "data" / "verify"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
DEFAULT_PATTERNS = CFG.get("verify_patterns", [])

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "pl-PL,pl;q=0.9", "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "ignore")

def read_url(url, patterns, count_patterns=()):
    try:
        html = re.sub(r"<[^>]+>", " ", get(url)); html = re.sub(r"\s+", " ", html)
    except Exception as e:
        return None, "błąd: " + repr(e)[:80]
    for pat in patterns:
        m = re.search(pat, html, re.I)
        if m: return int(m.group(1)), None
    for pat in count_patterns:
        n = len(re.findall(pat, html, re.I))
        if n: return n, None
    return None, "brak dopasowania; fragment: " + html[:160]

TOTAL_PAT = r"cała inwestycja składa się z (\d+) lokali"
def read_total(url):
    try:
        html = re.sub(r"<[^>]+>", " ", get(url)); html = re.sub(r"\s+", " ", html)
    except Exception:
        return None
    m = re.search(TOTAL_PAT, html, re.I)
    return int(m.group(1)) if m else None

def load(f):
    return json.loads(f.read_text("utf-8")) if f.exists() else {}

def save(f, d):
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d, ensure_ascii=False, indent=0), "utf-8")

def main():
    today = dt.date.today().isoformat()
    for inv in CFG["investments"]:
        ext, ver = inv.get("external"), inv.get("verify")
        if not ext and not ver: continue
        conf = ext or ver
        pats = conf.get("patterns") or DEFAULT_PATTERNS
        parts, errs = {}, {}
        for url in conf["urls"]:
            v, err = read_url(url, pats, conf.get("count_patterns", ()))
            if v is None: errs[url] = err; print(inv["id"], "!!", url, err)
            else: parts[url] = v; print(inv["id"], v, url)
        if not parts: continue
        if ext:
            # dostępność = pierwszy adres z odczytem (zachowanie dotychczasowe)
            f = OUT / f"{inv['id']}.json"; s = load(f)
            s[today] = parts[next(u for u in conf["urls"] if u in parts)]
            save(f, s)
            total = s[today]
        else:
            total = sum(parts.values())
        f = VER / f"{inv['id']}.json"; s = load(f)
        s[today] = {"total": total, "parts": parts, "mode": "primary" if ext else "sum"}
        tots = [read_total(u) for u in conf["urls"] if "rynekpierwotny" in u]
        if tots and all(t is not None for t in tots): s[today]["units_total"] = sum(tots)
        if errs: s[today]["errors"] = errs
        save(f, s)

if __name__ == "__main__":
    main()
