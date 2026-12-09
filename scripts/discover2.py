#!/usr/bin/env python3
"""Faza 2: katalogi XML -> dzienne pliki CSV; nagłówki i próbki CSV; brakujące źródła."""
import json, re, urllib.parse, sys
from pathlib import Path
import xml.etree.ElementTree as ET
sys.path.insert(0, str(Path(__file__).parent))
from discover import fetch, search_api, ROOT

OUT = ROOT / "data" / "discovery2"
CATALOGS = {
 "nowe-dabie": "https://semaco.voxdeveloper.com/files/dane_gov_pl/zmiany-cen-4.xml",
 "symbioza": "https://osiedlesymbioza.pl/wp-content/uploads/osiedlesymbioza.xml",
 "atal-zakole": "https://file.atal.pl/ustawa/ATAL_Spolka_Akcyjna.xml",
 "centralna-vita": "https://develia.pl/cennik/Develia_Vita_Sp__z_o_o_/Develia_Vita_Sp__z_o_o__UOJC.xml",
 "dd-kraków": "https://ddjawnosccen.dfs.core.windows.net/jawnosccen/ddkw/jawnoscCen.xml",
 "cyrino-trust": "https://trust.voxdeveloper.com/files/dane_gov_pl/zmiany-cen-26.xml",
 "bryksy-bluszcz": "https://bryksy.voxdeveloper.com/files/dane_gov_pl/zmiany-cen-4.xml",
 "noho-mogilska": "https://noho.onebutton.pl/integrations/gov-pl/transparent-pricing/2d2b5928-c427-4833-bbfd-f3aa6e46b2e7/prices.xml",
 "skanska": "https://saplsrdpd365products.blob.core.windows.net/xml/skanska-residential-ceny-ofertowe.xml",
 "dasta-park-lotnikow": "https://dastainvest.onebutton.pl/integrations/gov-pl/transparent-pricing/37898b02-e409-44e6-8a75-cc164bc73064/prices.xml",
 "dasta-1": "https://dastainvest.onebutton.pl/integrations/gov-pl/transparent-pricing/a528d182-e18d-47fc-a938-fb50c57c9546/prices.xml",
 "dasta-2": "https://dastainvest.onebutton.pl/integrations/gov-pl/transparent-pricing/dc09b61c-c07f-424d-9e10-bfe2acc6e5f5/prices.xml",
 "dasta-3": "https://dastainvest.onebutton.pl/integrations/gov-pl/transparent-pricing/dda592cf-0f5f-49d5-8fed-edb081c8fef4/prices.xml",
}
SEARCHES = ["Nowopark", "Strojniak Sp. K.", "Semaco", "Imperial Lavie", "Lavie", "Imperial Development Kraków", "PROINS S.A."]

def parse_catalog(body):
    root = ET.fromstring(body)
    res = []
    for e in root.iter():
        if e.tag.split('}')[-1] != "resource": continue
        d = {c.tag.split('}')[-1]: (c.text or "").strip() for c in e}
        if d.get("url"): res.append({"url": d["url"], "date": d.get("dataDate", "")})
    return res

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    report = {"catalogs": {}, "searches": {}}
    for q in SEARCHES:
        report["searches"][q] = [x for x in search_api(q, pages=2)]
    for key, url in CATALOGS.items():
        st, body, ct = fetch(url, timeout=90)
        rec = {"url": url, "status": st}
        if body is None:
            rec["error"] = ct; report["catalogs"][key] = rec; continue
        try:
            res = parse_catalog(body)
        except Exception as e:
            rec["error"] = "xml: " + str(e); rec["head"] = body[:300].decode("utf-8", "ignore"); report["catalogs"][key] = rec; continue
        csvs = sorted([r for r in res if re.search(r'\.(csv)(\?|$)', r["url"], re.I) or "csv" in r["url"].lower()], key=lambda r: r["date"])
        rec["resources_total"] = len(res); rec["csv_count"] = len(csvs)
        rec["date_min"] = csvs[0]["date"] if csvs else None; rec["date_max"] = csvs[-1]["date"] if csvs else None
        rec["non_csv_examples"] = [r["url"] for r in res if r not in csvs][:2]
        rec["csv_url_examples"] = [c["url"] for c in csvs[-2:]]
        rec["samples"] = {}
        for tag, item in (("latest", csvs[-1] if csvs else None), ("older", csvs[-30] if len(csvs) > 30 else None)):
            if not item: continue
            s2, b2, c2 = fetch(item["url"], timeout=90)
            if b2 is None:
                rec["samples"][tag] = {"url": item["url"], "status": s2, "error": c2}; continue
            txt = b2.decode("utf-8-sig", "ignore")
            lines = txt.splitlines()
            rec["samples"][tag] = {"url": item["url"], "date": item["date"], "bytes": len(b2), "lines": len(lines),
                                   "head": lines[:4]}
        report["catalogs"][key] = rec
        print(key, rec.get("csv_count"), rec.get("date_min"), rec.get("date_max"), flush=True)
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")

if __name__ == "__main__":
    main()
