#!/usr/bin/env python3
"""Pobiera dzienne pliki z cenami ofertowymi, wyciąga mieszkania, zapisuje zrzuty.
Tryby: locations (diagnostyka lokalizacji) | run (pobranie i zapis zrzutów)."""
import csv, io, json, re, sys, datetime as dt
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from discover import fetch, ROOT
from discover2 import parse_catalog

CFG = json.loads((ROOT / "config" / "investments.json").read_text("utf-8"))
SNAP = ROOT / "data" / "snapshots"
META = Path(__file__).resolve().parent.parent / "data" / "meta"
LOCDIR = ROOT / "data" / "locations"
csv.field_size_limit(10**8)

def num(v):
    if v is None: return None
    if isinstance(v, (int, float)): return float(v)
    s = str(v).strip().replace("\xa0", "").replace(" ", "")
    if not s or s.upper() == "X": return None
    if "," in s and "." in s: s = s.replace(".", "").replace(",", ".")
    else: s = s.replace(",", ".")
    try: return float(s)
    except ValueError: return None

def norm(h): return re.sub(r"\s+", " ", str(h)).strip().lower()
def clean(v): return str(v).strip() if v is not None else ""
def decode(b):
    for enc in ("utf-8-sig", "cp1250"):
        try: return b.decode(enc)
        except UnicodeDecodeError: pass
    return b.decode("utf-8", "ignore")

def read_rows(body, url):
    u = url.lower().split("?")[0]
    if u.endswith(".xlsx"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(body), read_only=True, data_only=True)
        out, empty = [], 0
        for r in wb[wb.sheetnames[0]].iter_rows(values_only=True):
            if all(c is None or str(c).strip() == "" for c in r):
                empty += 1
                if empty > 300: break
                continue
            empty = 0; out.append(list(r))
        return out
    txt = decode(body)
    first = txt.split("\n", 1)[0]
    delim = ";" if first.count(";") > first.count(",") else ","
    return list(csv.reader(io.StringIO(txt), delimiter=delim))

BAD_TYPE = re.compile(r"użytk|usług|komór|postoj|garaż|miejsce|parking|pomieszcz")
GOOD_TYPE = re.compile(r"mieszka|apartament|dom jednorodz")

def units_from_table(rows):
    if not rows: return []
    hdr = rows[0]; ppm2 = price = typ = None; locs = []; slocs = []; pdc = None
    for i, h in enumerate(hdr):
        n = norm(h)
        if pdc is None and n.startswith("data") and "cena lokalu" in n and "pomieszcz" not in n: pdc = i
        if not n or any(w in n for w in ("siedzib", "e-mail", "poczty", "telefon", "strona", "korespond")): continue
        is_date = n.startswith("data")
        if is_date: continue
        if ppm2 is None and n.startswith("cena") and not n.startswith("cena lokalu") and re.search(r"\bm ?2\b|1 m|m²", n) and not any(w in n for w in ("pomieszcz", "praw", "części")):
            ppm2 = i; continue
        if price is None and (n.startswith("cena lokalu") or n.startswith("cena brutto produktu") or n.startswith("cena produktu")) and "uwzględniająca" not in n:
            price = i; continue
        if typ is None and n.startswith("rodzaj") and ("nieruchomości" in n or "produktu" in n) and not any(w in n for w in ("części", "pomieszcz")):
            typ = i; continue
        if re.search(r"lokalizacji przedsięwzięcia|lokalizacja przedsięwzięcia|przestrzenn|budynek|^etap|nazwa inwestycji|nazwa przedsięwzięcia", n): locs.append(i)
        elif re.search(r"adresu lokalu|dodatkowe lokalizacje", n): slocs.append(i)
    out = []
    area_col = None
    if ppm2 is None or price is None:
        names = [norm(h) for h in hdr]
        ac = next((i for i, n in enumerate(names) if n.startswith("powierzchnia")), None)
        pc = next((i for i, n in enumerate(names) if n in ("cena", "cena mieszkania") or n.startswith("cena mieszkania") or n.startswith("cena brutto")), None)
        if ac is not None and pc is not None and "cena m2" in names:
            area_col, ppm2, price = ac, names.index("cena m2"), pc
            locs = [i for i, n in enumerate(names) if re.search(r"lokalizacji przedsięwzięcia|^la vie house", n)]
            typ = None
        else:
            return out
    for r in rows[1:]:
        if len(r) <= max(ppm2, price): continue
        p2, pr = num(r[ppm2]), num(r[price])
        if not p2 or not pr or p2 <= 0 or pr <= 0: continue
        if typ is not None and typ < len(r):
            t = norm(r[typ])
            if t and t != "x" and (BAD_TYPE.search(t) or not GOOD_TYPE.search(t)): continue
        area = num(r[area_col]) if area_col is not None and area_col < len(r) else pr / p2
        if not area or not 10 <= area <= 400 or not 6000 <= p2 <= 50000: continue
        if area_col is not None and typ is None and norm(r[0]) and BAD_TYPE.search(norm(r[0])): continue
        join = lambda cols: " | ".join(clean(r[i]) for i in cols if i < len(r) and clean(r[i]).lower() not in ("", "x")).lower()
        loc = join(locs) or join(slocs)
        pdate = None
        if pdc is not None and pdc < len(r):
            mm = re.search(r"(20\d{2})-(\d{2})-(\d{2})", str(r[pdc]))
            if mm: pdate = mm.group(0)
        out.append({"loc": loc, "area": round(area, 2), "ppm2": round(p2, 2), "price": round(pr, 2), "pdate": pdate})
    return out

def units_from_json(body):
    data = json.loads(decode(body)); out = []
    if isinstance(data, dict): data = data.get("data") or data.get("projects") or [data]
    for proj in data:
        base = f"{proj.get('project_name','')} {proj.get('address','')} {proj.get('city','')}".lower()
        for p in proj.get("products", []) or []:
            cat = norm(p.get("category", ""))
            if cat and not GOOD_TYPE.search(cat): continue
            if "sprzed" in norm(p.get("status", "")): continue
            a, p2, pr = num(p.get("area")), num(p.get("price_s2m")), num(p.get("price_total_brutto"))
            if not a or not pr: continue
            if not p2: p2 = pr / a
            out.append({"loc": base, "area": round(a, 2), "ppm2": round(p2, 2), "price": round(pr, 2), "status": norm(p.get("status", ""))})
    return out

def parse_file(body, url):
    if url.lower().split("?")[0].endswith(".json"): return units_from_json(body)
    return units_from_table(read_rows(body, url))

def date_from(text):
    m = re.search(r"(20\d{2})[-_.](\d{2})[-_.](\d{2})", text or "")
    if m: return f"{m[1]}-{m[2]}-{m[3]}"
    m = re.search(r"(\d{2})[-_.](\d{2})[-_.](20\d{2})", text or "")
    return f"{m[3]}-{m[2]}-{m[1]}" if m else ""

def list_files(src):
    out = []
    if src["kind"] == "catalog":
        st, b, _ = fetch(src["url"], timeout=120)
        if b is None: return out
        for r in parse_catalog(b):
            u = r["url"].lower().split("?")[0]
            if any(u.endswith(e) for e in src["ext"]):
                d = (r["date"] or "")[:10] or date_from(r["url"])
                if d: out.append((d, r["url"]))
    else:
        for ds in src["datasets"]:
            page = 1
            while page < 20:
                st, b, _ = fetch(f"https://api.dane.gov.pl/1.4/datasets/{ds}/resources?per_page=100&page={page}&sort=-data_date", timeout=90)
                if b is None: break
                j = json.loads(b)
                for it in j.get("data", []):
                    a = it.get("attributes", {})
                    fu = a.get("file_url") or a.get("download_url")
                    d = (a.get("data_date") or "")[:10] or date_from(a.get("title", "")) or date_from(fu or "")
                    if fu and d and fu.lower().split("?")[0].endswith((".csv", ".xlsx", ".json")): out.append((d, fu))
                if not j.get("links", {}).get("next"): break
                page += 1
    return sorted(set(out))

def choose(files, have):
    """Dni co ~7 dni wstecz od najnowszego + najnowszy; pomija te, które mamy (±3 dni)."""
    files = [f for f in files if f[0] >= CFG["first_date"]]
    if not files: return []
    dates = [dt.date.fromisoformat(f[0]) for f in files]
    chosen, cur = [files[-1]], dates[-1]
    for k in range(len(files) - 2, -1, -1):
        if (cur - dates[k]).days >= 7: chosen.append(files[k]); cur = dates[k]
    haved = [dt.date.fromisoformat(d) for d in have]
    return [f for f in chosen if not any(abs((dt.date.fromisoformat(f[0]) - h).days) <= 2 for h in haved)]

def matches(inv, loc): 
    return not inv["match"] or any(m in loc for m in inv["match"])

def load_snap(inv_id):
    p = SNAP / f"{inv_id}.json"
    return json.loads(p.read_text("utf-8")) if p.exists() else {}

def fetch_units(item):
    d, url = item
    st, b, _ = fetch(url, timeout=180)
    if b is None: return d, url, None, f"http {st}"
    try: return d, url, parse_file(b, url), None
    except Exception as e: return d, url, None, f"parse: {e!r}"

def main(mode):
    SNAP.mkdir(parents=True, exist_ok=True); LOCDIR.mkdir(parents=True, exist_ok=True)
    log = {}
    for key, src in CFG["sources"].items():
        invs = [i for i in CFG["investments"] if i["source"] == key]
        if not invs and mode == "run": continue
        files = list_files(src)
        rec = {"files": len(files), "range": [files[0][0], files[-1][0]] if files else None}
        if not files: log[key] = rec; print(key, "BRAK PLIKÓW", flush=True); continue
        if mode == "locations":
            d, url, units, err = fetch_units(files[-1])
            rec.update({"latest": d, "url": url, "err": err})
            locs = {}
            for u in units or []:
                s = locs.setdefault(u["loc"][:160], {"n": 0, "min": 1e9, "max": 0, "status": {}})
                s["n"] += 1; s["min"] = min(s["min"], u["ppm2"]); s["max"] = max(s["max"], u["ppm2"])
                if u.get("status"): s["status"][u["status"]] = s["status"].get(u["status"], 0) + 1
            rec["units"] = len(units or [])
            (LOCDIR / f"{key}.json").write_text(json.dumps(locs, ensure_ascii=False, indent=1), "utf-8")
        else:
            snaps = {i["id"]: load_snap(i["id"]) for i in invs}
            have = set.intersection(*[set(s) for s in snaps.values()]) if snaps else set()
            todo = choose(files, have)
            rec["todo"] = len(todo); errs = []
            with ThreadPoolExecutor(6) as ex:
                for d, url, units, err in ex.map(fetch_units, todo):
                    if units is None: errs.append([d, err]); continue
                    for inv in invs:
                        snaps[inv["id"]][d] = [[u["area"], u["ppm2"], u["price"]] for u in units if matches(inv, u["loc"])]
            for inv in invs:
                (SNAP / f"{inv['id']}.json").write_text(json.dumps(snaps[inv["id"]], separators=(",", ":")), "utf-8")
            try:
                d0, u0, un0, e0 = fetch_units(files[-1]); META.mkdir(parents=True, exist_ok=True)
                for inv in invs:
                    mu = [u for u in (un0 or []) if matches(inv, u["loc"])]
                    pds = sorted(u["pdate"] for u in mu if u.get("pdate"))
                    (META / f"{inv['id']}.json").write_text(json.dumps({"date": d0, "units": len(mu), "first_price": pds[0] if pds else None}), "utf-8")
            except Exception as e: print("meta ERR", key, repr(e)[:80])
            rec["errors"] = errs[:5]; rec["error_count"] = len(errs)
            rec["inv"] = {i["id"]: {"snapshots": len(snaps[i["id"]]), "latest_units": len(snaps[i["id"]][max(snaps[i["id"]])]) if snaps[i["id"]] else 0} for i in invs}
        log[key] = rec
        print(key, json.dumps({k: v for k, v in rec.items() if k != "url"}, ensure_ascii=False)[:300], flush=True)
    (ROOT / "data" / f"collect_{mode}.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), "utf-8")

def debug(key):
    src = CFG["sources"][key]; files = list_files(src)
    print(key, len(files), files[:1], files[-2:])
    if not files: return
    d, url = files[-1]; st, b, _ = fetch(url, timeout=180)
    print("URL", url, "HTTP", st, "bytes", len(b) if b else 0)
    if not b: return
    if url.lower().split("?")[0].endswith(".json"):
        print(decode(b)[:1500]); return
    rows = read_rows(b, url)
    print("rows", len(rows))
    for i, h in enumerate(rows[0] if rows else []): print(i, str(h)[:140])
    for r in rows[1:3]: print([str(c)[:40] for c in r])
    print("parsed units:", len(units_from_table(rows)))

def peek(key, day):
    files = list_files(CFG["sources"][key])
    d, url = min(files, key=lambda f: abs((dt.date.fromisoformat(f[0]) - dt.date.fromisoformat(day)).days))
    st, b, _ = fetch(url, timeout=180)
    print("##", key, d, url, "HTTP", st, "bytes", len(b) if b else 0)
    if not b: return
    rows = read_rows(b, url)
    print("rows", len(rows))
    for i, h in enumerate(rows[0] if rows else []): print(i, str(h)[:120])
    for r in rows[1:4]: print([str(c)[:30] for c in r if str(c).strip()])
    ids = [i for i, h in enumerate(rows[0]) if "nadany przez" in norm(h) or norm(h) == "id nieruchomości"]
    for i in ids: print("unikalne", norm(rows[0][i])[:30], len({r[i] for r in rows[1:] if len(r) > i}))
    print("parsed units:", len(units_from_table(rows)))

def rowcounts(key, n):
    files = list_files(CFG["sources"][key]); n = int(n)
    step = max(1, len(files) // n)
    for d, url in files[::step]:
        st, b, _ = fetch(url, timeout=180)
        try:
            rows = read_rows(b, url) if b else []
            print(d, "rows", len(rows) - 1, "parsed", len(units_from_table(rows)), url.rsplit("/", 1)[-1][:60], flush=True)
        except Exception as e: print(d, "ERR", repr(e)[:80], flush=True)

def locs_at(key, day):
    files = list_files(CFG["sources"][key])
    d, url = min(files, key=lambda f: abs((dt.date.fromisoformat(f[0]) - dt.date.fromisoformat(day)).days))
    st, b, _ = fetch(url, timeout=180)
    units = parse_file(b, url); c = {}
    for u in units: c[u["loc"][:150]] = c.get(u["loc"][:150], 0) + 1
    print("##", key, d, len(units))
    for l, n in sorted(c.items(), key=lambda x: -x[1]): print(n, l)

def scan(prefix, a, b):
    for n in range(int(a), int(b) + 1):
        url = prefix.replace("{n}", str(n))
        st, body, _ = fetch(url, timeout=60)
        t = (body or b"").decode("utf-8", "ignore")
        titles = re.findall(r"<title><polish>(.*?)</polish>", t)
        print(n, st, len(body or b""), [x[:110] for x in titles[:2]], flush=True)

def raw(key):
    src = CFG["sources"][key]
    if src["kind"] == "catalog":
        st, b, ct = fetch(src["url"], timeout=120)
        print(key, "HTTP", st, ct, len(b) if b else 0); print((b or b"")[:700].decode("utf-8", "ignore"))
        print("parsed", len(parse_catalog(b)) if b else 0, [r["url"] for r in (parse_catalog(b) if b else [])[:3]])
    else:
        for ds in src["datasets"]:
            st, b, ct = fetch(f"https://api.dane.gov.pl/1.4/datasets/{ds}/resources?per_page=3&sort=-data_date", timeout=90)
            print(key, ds, "HTTP", st, ct); print((b or b"")[:1500].decode("utf-8", "ignore"))
            st, b, ct = fetch(f"https://api.dane.gov.pl/1.4/datasets/{ds}", timeout=90)
            print("DATASET", st); print((b or b"")[:800].decode("utf-8", "ignore"))

def api(path):
    st, b, ct = fetch("https://api.dane.gov.pl/1.4/" + path, timeout=90)
    print("##", path, "HTTP", st)
    t = (b or b"").decode("utf-8", "ignore"); print(t[:1800])
    i = t.find('"relationships"')
    if i >= 0: print("REL", t[i:i + 700])

def ds(*ids):
    for i in ids:
        st, b, ct = fetch(f"https://api.dane.gov.pl/1.4/datasets/{i}", timeout=60)
        try:
            a = json.loads(b)["data"]["attributes"]
            print(i, a.get("title", "")[:130], "|", (a.get("source") or {}).get("url"), "|", a.get("modified"))
        except Exception: print(i, "HTTP", st)

def search(q):
    from discover import search_api
    seen = set()
    for x in search_api(q, pages=3):
        t = x.get("title", "")
        if t and x.get("type") == "common" and not re.search(r"\d{2}[.-]\d{2}[.-]\d{2,4}|\d{4}-\d{2}-\d{2}", t):
            print(x["id"], t[:120], "|", x.get("source_url") or "")

if __name__ == "__main__":
    m = sys.argv[1] if len(sys.argv) > 1 else "run"
    if m == "debug":
        for k in sys.argv[2:]: debug(k)
    elif m == "rowcounts":
        rowcounts(sys.argv[2], sys.argv[3])
    elif m == "locs":
        locs_at(sys.argv[2], sys.argv[3])
    elif m == "scan":
        scan(sys.argv[2], sys.argv[3], sys.argv[4])
    elif m == "raw":
        for k in sys.argv[2:]: raw(k)
    elif m == "api":
        for k in sys.argv[2:]: api(k)
    elif m == "ds":
        ds(*sys.argv[2:])
    elif m == "peek":
        peek(sys.argv[2], sys.argv[3])
    elif m == "peekall":
        day = sys.argv[2]
        for k in sys.argv[3:]:
            try: peek(k, day)
            except Exception as e: print("ERR", k, repr(e)[:100])
    elif m == "web":
        import re as _re, html as _h, urllib.request as _u
        for url in sys.argv[2].split(","):
            print("#####", url)
            try:
                req = _u.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36", "Accept-Language": "pl-PL,pl;q=0.9"})
                t = _u.urlopen(req, timeout=60).read().decode("utf-8", "ignore")
            except Exception as e:
                print("ERR", repr(e)[:100]); continue
            t = _re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", t, flags=_re.S)
            t = _h.unescape(_re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", " ", t)))
            print("LEN", len(t))
            for kw in sys.argv[3:]:
                print("COUNT", kw, len(_re.findall(kw, t, _re.I)))
                for mm in list(_re.finditer(kw, t, _re.I))[:3]:
                    print("##", kw, "::", t[max(0, mm.start()-100):mm.end()+140])
    elif m == "search":
        for q in sys.argv[2:]: print("###", q); search(q)
    else:
        main(m)
