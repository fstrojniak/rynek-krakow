#!/usr/bin/env python3
"""Faza 3: formaty xlsx/json, Proins, Home Imperial, Semaco (Nowopark)."""
import io, json, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from discover import fetch, search_api, ROOT, page_links
from discover2 import parse_catalog, CATALOGS
OUT = ROOT / "data" / "discovery3"

def raw(url, n=2500):
    st, b, ct = fetch(url, timeout=60)
    return {"url": url, "status": st, "head": (b[:n].decode("utf-8", "ignore") if b else ct)}

def latest(cat_url, exts):
    st, b, _ = fetch(cat_url, timeout=90)
    res = [r for r in parse_catalog(b) if any(r["url"].lower().split("?")[0].endswith(e) for e in exts)]
    res.sort(key=lambda r: r["date"]); return res

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rep = {}
    rep["api_proins_ds"] = raw("https://api.dane.gov.pl/1.4/datasets/21828", 3000)
    rep["api_proins_res"] = raw("https://api.dane.gov.pl/1.4/datasets/21828/resources?per_page=3&sort=-data_date", 2500)
    rep["api_imperial_ds"] = raw("https://api.dane.gov.pl/1.4/datasets/15450", 3000)
    rep["api_imperial_res"] = raw("https://api.dane.gov.pl/1.4/datasets/15450/resources?per_page=3&sort=-data_date", 2500)
    # Semaco / Strojniak
    seen = {}
    for q in ["Strojniak", "Strojniak sp. k. Sołtysowska", "Semaco TF Investment", "Sołtysowska Strojniak"]:
        for x in search_api(q, pages=3):
            t = re.sub(r"\s*\d{4}-\d{2}-\d{2}.*$", "", x.get("title", ""))
            if t and t not in seen: seen[t] = {"id": x.get("id"), "src": x.get("source_url"), "inst": x.get("institution")}
    rep["semaco_titles"] = seen
    for name, u in [("nowopark", "https://nowopark.pl/"), ("nowedabie", "https://nowedabie.pl/")]:
        p = page_links(u)
        st, b, _ = fetch(u)
        html = b.decode("utf-8", "ignore") if b else ""
        rep["page_" + name] = {"links": p.get("links"), "all_cen_links": sorted(set(re.findall(r'href=["\']([^"\']*(?:cen|dane|jawn)[^"\']*)["\']', html, re.I)))[:20],
                               "sp_k": re.findall(r'[^<>]{0,60}sp\. ?k\.[^<>]{0,40}', html)[:5]}
    # Develia json
    try:
        r = latest(CATALOGS["centralna-vita"], [".json"])
        rep["develia_json_count"] = len(r); rep["develia_json"] = raw(r[-1]["url"], 2500)
    except Exception as e: rep["develia_json_err"] = str(e)
    # xlsx: Atal, Dom Development
    try:
        import openpyxl
    except ImportError:
        openpyxl = None
    for key, cat in [("atal", CATALOGS["atal-zakole"]), ("dd", CATALOGS["dd-kraków"])]:
        try:
            r = latest(cat, [".xlsx"])
            rep[key + "_xlsx_count"] = len(r); rep[key + "_xlsx_range"] = [r[0]["date"], r[-1]["date"]]
            st, b, ct = fetch(r[-1]["url"], timeout=120)
            info = {"url": r[-1]["url"], "status": st, "bytes": len(b) if b else 0}
            if b and openpyxl:
                wb = openpyxl.load_workbook(io.BytesIO(b), read_only=True, data_only=True)
                info["sheets"] = wb.sheetnames
                ws = wb[wb.sheetnames[0]]
                rows = list(ws.iter_rows(values_only=True))
                info["rows"] = len(rows)
                info["header"] = [str(c) for c in rows[0]] if rows else []
                info["samples"] = [[str(c) for c in r_] for r_ in rows[1:4]]
            rep[key + "_xlsx"] = info
        except Exception as e:
            rep[key + "_err"] = repr(e)
    (OUT / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str), "utf-8")
    print("ok")

if __name__ == "__main__":
    main()
