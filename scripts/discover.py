#!/usr/bin/env python3
"""Faza 1: rozpoznanie źródeł danych. Zapisuje próbki do data/discovery/."""
import json, re, sys, time, urllib.request, urllib.parse, urllib.error
from collections import Counter
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "discovery"
UA = "Mozilla/5.0 (compatible; rynek-krakow-monitor/1.0)"

def fetch(url, timeout=45, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read(), r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            last = (e.code, str(e)); 
            if e.code in (403, 404, 410): break
        except Exception as e:
            last = (0, str(e))
        time.sleep(2 * (i + 1))
    return last[0], None, last[1]

def page_links(url):
    st, body, ct = fetch(url)
    if body is None:
        return {"status": st, "error": ct, "links": []}
    html = body.decode("utf-8", "ignore")
    links = set()
    for m in re.finditer(r'href=["\']([^"\']+)["\']', html, re.I):
        h = m.group(1)
        if re.search(r'(\.xml|\.csv|dane\.gov|ceny-ofert|jawno|cennik|prices)', h, re.I):
            links.add(urllib.parse.urljoin(url, h))
    dev = re.findall(r'(?:Sp\. ?z o\.o\.|sp\. ?z o\.o\.|S\.A\.|sp\. ?k\.|sp\.j\.)[^<]{0,80}', html)[:5]
    return {"status": st, "links": sorted(links)[:30], "company_hints": dev,
            "title": (re.search(r'<title>(.*?)</title>', html, re.S) or [None, ""])[1].strip()[:150]}

def search_api(q, pages=2):
    res = []
    for p in range(1, pages + 1):
        url = "https://api.dane.gov.pl/1.4/search?" + urllib.parse.urlencode({"q": q, "per_page": 20, "page": p})
        st, body, ct = fetch(url)
        if body is None:
            res.append({"error": ct, "status": st, "url": url}); break
        try:
            j = json.loads(body)
        except Exception as e:
            res.append({"error": "json: " + str(e), "head": body[:200].decode("utf-8", "ignore")}); break
        for it in j.get("data", []):
            a = it.get("attributes", {})
            res.append({"id": it.get("id"), "type": it.get("type"), "title": re.sub(r"</?mark>", "", a.get("title", "")),
                        "source_url": (a.get("source") or {}).get("url"), "modified": a.get("modified"),
                        "institution": (a.get("institution") or {}).get("title") if isinstance(a.get("institution"), dict) else a.get("institution"),
                        "attr_keys": sorted(a.keys())[:40]})
    return res

def flatten(el, prefix=""):
    d = {}
    for ch in el:
        tag = ch.tag.split('}')[-1]
        key = f"{prefix}{tag}"
        if len(ch):
            d.update(flatten(ch, key + "."))
        else:
            d[key] = (ch.text or "").strip()
    for k, v in el.attrib.items():
        d[f"{prefix}@{k}"] = v
    return d

def analyse_xml(body):
    try:
        root = ET.fromstring(body)
    except Exception as e:
        return {"parse_error": str(e), "head": body[:400].decode("utf-8", "ignore")}
    cnt = Counter()
    def walk(el, depth):
        for ch in el:
            cnt[(depth, ch.tag.split('}')[-1])] += 1
            if depth < 4: walk(ch, depth + 1)
    walk(root, 1)
    rep = [(k, v) for k, v in cnt.items() if v > 1]
    rep.sort(key=lambda kv: (-kv[1], kv[0][0]))
    out = {"root": root.tag.split('}')[-1], "bytes": len(body), "top_repeats": [[k[1], k[0], v] for k, v in rep[:6]]}
    if rep:
        tag = rep[0][0][1]
        items = [e for e in root.iter() if e.tag.split('}')[-1] == tag]
        out["item_tag"] = tag; out["item_count"] = len(items)
        out["samples"] = [flatten(e) for e in items[:3]]
        keys = Counter(); 
        for e in items[:200]: keys.update(flatten(e).keys())
        out["field_frequency"] = dict(keys.most_common(80))
    else:
        out["samples"] = [flatten(root)]
    return out

def main():
    cfg = json.loads((ROOT / "config" / "investments.json").read_text("utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    xml_done = {}
    for inv in cfg["investments"]:
        rec = {"id": inv["id"], "name": inv["name"]}
        if inv.get("page"):
            rec["page"] = page_links(inv["page"])
        rec["api"] = {q: search_api(q) for q in inv.get("queries", [])}
        urls = [inv["xml"]] if inv.get("xml") else []
        urls += [l for l in (rec.get("page", {}).get("links") or []) if re.search(r'\.(xml|csv)(\?|$)', l, re.I)]
        rec["xml"] = {}
        for u in urls[:4]:
            if u in xml_done: rec["xml"][u] = {"same_as_earlier": True}; continue
            st, body, ct = fetch(u, timeout=90)
            info = {"status": st, "content_type": ct}
            if body is not None:
                info.update(analyse_xml(body) if not u.lower().endswith(".csv") else {"csv_head": body[:600].decode("utf-8", "ignore")})
            else:
                info["error"] = ct
            rec["xml"][u] = info; xml_done[u] = True
        (OUT / f"{inv['id']}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), "utf-8")
        print(inv["id"], "page:", rec.get("page", {}).get("status"), "xml:", {k[-40:]: v.get("status") for k, v in rec["xml"].items()}, flush=True)

if __name__ == "__main__":
    main()
