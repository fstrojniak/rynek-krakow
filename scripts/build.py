#!/usr/bin/env python3
"""Buduje site/data.json ze snapshotów data/snapshots/<id>.json.

Snapshot: {data: [[powierzchnia, cena_m2, cena_całkowita], ...]} = lokale dostępne w ofercie.
Sprzedaż = lokal, który zniknął z oferty między dwoma kolejnymi snapshotami
(dopasowanie po powierzchni, bo ID w plikach deweloperów bywają niestabilne).
"""
import json, statistics
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config" / "investments.json").read_text("utf-8"))
SMALL = CFG["size_thresholds_m2"]["small_max"]
MEDIUM = CFG["size_thresholds_m2"]["medium_max"]
REPORT_FROM = CFG.get("report_from", "2026-01-01")
EXT_MIN_DAYS = 60   # tyle dni historii dostępności z portalu potrzeba, by tempo z portalu było „mierzone", a nie ≈
TEMPO_WINDOW = 180   # dni: jedno okno liczenia tempa dla wszystkich inwestycji, gdzie mamy historię   # sprzedaż raportujemy od tej daty
SNAP = ROOT / "data" / "snapshots"
OUT = ROOT / "site"


def bucket(area):
    return "small" if area <= SMALL else ("medium" if area <= MEDIUM else "large")


def wavg(units):
    """Średnia ważona powierzchnią cena za m² (= suma cen / suma m²)."""
    a = sum(u[0] for u in units)
    return round(sum(u[0] * u[1] for u in units) / a) if a else None


def stats(units):
    return {"count": len(units), "avg_ppm2": wavg(units), "area": round(sum(u[0] for u in units), 1)}


def by_bucket(units):
    g = defaultdict(list)
    for u in units:
        g[bucket(u[0])].append(u)
    return {b: stats(g.get(b, [])) for b in ("small", "medium", "large")}


def clean(snaps):
    """Odrzuca 'doliny' – snapshoty, w których plik był niepełny (<50% sąsiadów)."""
    dates = sorted(snaps)
    keep, dropped = [], []
    for i, d in enumerate(dates):
        n = len(snaps[d])
        if 0 < i < len(dates) - 1:
            lo = min(len(snaps[dates[i - 1]]), len(snaps[dates[i + 1]]))
            if lo >= 10 and n < 0.5 * lo:
                dropped.append(d)
                continue
        keep.append(d)
    return keep, dropped


def diff(prev, cur):
    """Zwraca (sprzedane, dodane) – listy jednostek [area, ppm2, price]."""
    pa = defaultdict(list)
    ca = defaultdict(list)
    for u in prev:
        pa[round(u[0], 2)].append(u)
    for u in cur:
        ca[round(u[0], 2)].append(u)
    sold, added = [], []
    for a in set(pa) | set(ca):
        p, c = list(pa.get(a, [])), list(ca.get(a, []))
        # 1) dokładne dopasowanie (powierzchnia + cena m²)
        for u in list(p):
            for v in c:
                if abs(u[1] - v[1]) < 1:
                    p.remove(u); c.remove(v); break
        # 2) reszta parowana po samej powierzchni (zmiana ceny)
        while p and c:
            p.pop(); c.pop()
        sold += p
        added += c
    return sold, added


def apply_external(inv, res, warn):
    """Plik dewelopera obejmuje cały budynek (też sprzedane) – dostępność i sprzedaż bierzemy z portalu."""
    res["full_list"] = True
    f = ROOT / "data" / "external" / f"{inv['id']}.json"
    ext = json.loads(f.read_text("utf-8")) if f.exists() else {}
    dates = sorted(ext)
    res["available"]["count"] = ext[dates[-1]] if dates else None
    res["available"]["area"] = None
    for b in res["available_by_size"].values():
        b["count"] = None
    res["external_since"] = dates[0] if dates else None
    res["_ext_span"] = (dates[0], dates[-1]) if dates else None
    drops, ledger = [], []
    for a, b in zip(dates, dates[1:]):
        d = ext[a] - ext[b]
        if d > 0:
            ledger.append((b, d))
    have = {h["date"] for h in res["history"]}
    for h in res["history"]:
        h["available"] = ext.get(h["date"])
        h["sold_cum"] = sum(x for dd, x in ledger if dd <= h["date"]) if dates and h["date"] >= dates[0] else None
        h.pop("sold", None); h.pop("added", None)
    for d in dates:
        if d not in have:
            res["history"].append({"date": d, "available": ext[d], "avg_ppm2": None, "sold_cum": sum(x for dd, x in ledger if dd <= d)})
    res["history"].sort(key=lambda h: h["date"])
    monthly = defaultdict(int)
    for d, x in ledger:
        monthly[d[:7]] += x
    # do tempa: spadki dostępności z portalu; skok > 15 lokali w jednym kroku to zmiana cennika/wycofanie, nie sprzedaż
    res["_ext_drops"] = [(d, x) for d, x in ledger if x <= 15]
    total = sum(x for _, x in ledger)
    res["sold"] = {"count": total, "area": None, "avg_ppm2": None, "added_to_offer": 0, "returned_to_offer": 0,
                   "by_size": {k: {"count": None, "avg_ppm2": None, "area": None} for k in ("small", "medium", "large")}}
    last = date.fromisoformat(dates[-1]).toordinal() - 30 if dates else 0
    res["sold_last_30d"] = sum(x for d, x in ledger if date.fromisoformat(d).toordinal() > last)
    res["monthly"] = [{"month": m, "sold": v, "avg_ppm2": None} for m, v in sorted(monthly.items())]
    res["data_since_file"] = res["data_since"]
    if dates:
        res["data_since"] = dates[0]
    res["avg_note"] = "Ceny za m² z cennika całego budynku (łącznie ze sprzedanymi) – to nie jest średnia z oferty bieżącej."
    warn[:] = [w for w in warn if not w.startswith("Skład oferty")]
    warn.append("Plik dewelopera zawiera cały budynek (także sprzedane lokale). Dostępność i sprzedaż liczymy ze strony portalu od "
                + (dates[0] if dates else "– (brak odczytu)") + "; średnie ceny za m² dotyczą całego cennika.")

def apply_internal(inv, res, cur, warn):
    """Własne inwestycje: sprzedaż z wewnętrznych wykazów umów (deweloperskich i rezerwacyjnych), bez danych osobowych.
    Plik publiczny zawiera cały budynek, więc lokale z umów/rezerwacji odejmujemy od listy."""
    f = ROOT / "data" / "internal" / "own_sales.json"
    if not f.exists():
        return
    d = json.loads(f.read_text("utf-8")).get(inv["id"])
    if not d:
        return
    contracts, reservations = d["contracts"], d["reservations"]
    left = [list(u) for u in cur]
    def take(a, p):
        best = None
        for k, u in enumerate(left):
            if abs(u[0] - a) < 0.011 and (best is None or abs(u[1] - p) < abs(left[best][1] - p)):
                best = k
        if best is not None:
            left.pop(best)
    for a, p, _ in contracts + reservations:
        take(a, p)
    res["full_list"] = True
    res["internal"] = True
    res["available"] = stats(left)
    if inv.get("total_units"):
        res["available"]["count"] = max(0, inv["total_units"] - len(contracts) - len(reservations))
        warn.append(f"Liczba dostępnych = {inv['total_units']} mieszkań w inwestycji − umowy deweloperskie − rezerwacje (plik publiczny zawiera też pozycje, które nie są mieszkaniami). Rozbicie wg metrażu i ceny pochodzą z pliku publicznego.")
    res["available_by_size"] = by_bucket(left)
    cu = [(c[0], c[1]) for c in contracts]
    cu = [(a, p, a * p) for a, p in cu]
    def agg(units):
        return {"count": len(units), "area": round(sum(u[0] for u in units), 1), "avg_ppm2": wavg([[u[0], u[1]] for u in units])}
    su = [[a, p] for a, p, _ in cu]
    res["sold"] = {**agg(su), "by_size": by_bucket([[a, p, 0] for a, p in su]), "added_to_offer": 0, "returned_to_offer": 0}
    res["reserved"] = agg([[r[0], r[1]] for r in reservations])
    res["pum"] = d["pum"]
    res["sold_pct_pum"] = round(100 * res["sold"]["area"] / d["pum"], 1)
    res["reserved_pct_pum"] = round(100 * res["reserved"]["area"] / d["pum"], 1)
    month = defaultdict(lambda: {"n": 0, "v": 0.0, "a": 0.0})
    for a, p, m in contracts:
        if m:
            m = m[:7]
            month[m]["n"] += 1; month[m]["v"] += a * p; month[m]["a"] += a
    res["monthly"] = [{"month": m, "sold": v["n"], "avg_ppm2": round(v["v"] / v["a"])} for m, v in sorted(month.items())]
    undated = sum(1 for c in contracts if not c[2])
    cut = (date.fromisoformat(res["last_date"]) - timedelta(days=30)).isoformat()[:7]
    res["sold_last_30d"] = sum(1 for c in contracts if c[2] and c[2][:7] >= cut)
    res["sold_undated"] = undated
    res["history"] = [{"date": h["date"], "available": None, "avg_ppm2": None, "sold_cum": None} for h in res["history"]][:0]
    res["history"].append({"date": res["last_date"], "available": res["available"]["count"], "avg_ppm2": res["available"]["avg_ppm2"], "sold_cum": res["sold"]["count"]})
    res["avg_note"] = "Sprzedaż z wewnętrznych wykazów umów (stan z " + json.loads(f.read_text("utf-8")).get("as_of", "?") + "); oferta = plik publiczny minus lokale sprzedane i zarezerwowane."
    warn[:] = [w for w in warn if not w.startswith("Skład oferty")]
    warn.append("Sprzedaż i rezerwacje z wewnętrznych wykazów umów (stan z " + json.loads(f.read_text("utf-8")).get("as_of", "?") + "), nie z plików publicznych. Do aktualizacji potrzebny jest ponowny odczyt wykazów.")

def apply_verify(inv, res):
    """Porównanie liczby lokali dostępnych z pliku dewelopera (lub z naszego przeliczenia) z odczytem z portali."""
    if inv.get("trust_file"):
        res["verify"] = {"status": "none", "note": "Liczone wg pliku dewelopera (decyzja: plik jest źródłem nadrzędnym, portale nie są porównywane)."}
        return
    f = ROOT / "data" / ("external" if inv.get("external") else "verify") / f"{inv['id']}.json"
    vf = ROOT / "data" / "verify" / f"{inv['id']}.json"
    data = json.loads(vf.read_text("utf-8")) if vf.exists() else {}
    if not data:
        res["verify"] = {"status": "none", "note": "Brak niezależnego źródła do porównania." if not (inv.get("verify") or inv.get("external"))
                         else "Odczyt z portalu jeszcze nie wykonany (pierwszy po najbliższej aktualizacji)."}
        return
    days = sorted(data)
    d = days[-1]; e = data[d]
    parts = list(e.get("parts", {}).items())
    ours = res["available"]["count"]
    portal = e["total"]
    v = {"date": d, "portal": portal, "ours": ours, "parts": [{"url": u, "n": n} for u, n in parts],
         "history": [{"date": x, "portal": data[x]["total"]} for x in days[-8:]], "file_date": res["last_date"]}
    if inv.get("external"):
        vals = [n for _, n in parts]
        if len(vals) >= 2:
            spread = max(vals) - min(vals)
            tol = max(3, round(0.1 * max(vals)))
            v.update(status="ok" if spread <= tol else "warn", mode="portals",
                     note=f"Dostępność pochodzi z portalu (plik zawiera cały budynek). Dwa portale: {', '.join(map(str, vals))}.")
        else:
            v.update(status="single", mode="portal",
                     note="Dostępność pochodzi z portalu (plik dewelopera zawiera cały budynek); brak drugiego portalu do porównania.")
    else:
        diff = ours - portal if ours is not None else None
        tol_ok = max(3, round(0.10 * portal)); tol_warn = max(6, round(0.25 * portal))
        if diff is None: st = "none"
        elif abs(diff) <= tol_ok: st = "ok"
        elif abs(diff) <= tol_warn: st = "warn"
        else: st = "bad"
        v.update(status=st, mode="file", diff=diff)
        if len(parts) > 1: v["note"] = "Portal: suma etapów (" + " + ".join(str(n) for _, n in parts) + ")."
    if e.get("errors"): v["errors"] = len(e["errors"])
    res["verify"] = v


META = ROOT / "data" / "meta"

def sales_model(inv, res):
    """Tempo sprzedaży: z pomiaru (znikanie z pliku / umowy), albo szacunek = (łącznie lokali − dostępne) / miesiące sprzedaży."""
    last = date.fromisoformat(res["last_date"])
    mf = META / f"{inv['id']}.json"
    meta = json.loads(mf.read_text("utf-8")) if mf.exists() else {}
    vf = ROOT / "data" / "verify" / f"{inv['id']}.json"
    vd = json.loads(vf.read_text("utf-8")) if vf.exists() else {}
    units_total = vd[sorted(vd)[-1]].get("units_total") if (vd and not inv.get("trust_file")) else None
    avail = res["available"]["count"]
    full = bool(inv.get("full_list"))
    total = inv.get("total_units") or units_total or (meta.get("units") if (full or inv.get("internal")) else None)
    def months(a, b):
        return max(1.0, (b - a).days / 30.44)
    t = {"kind": None, "sold": None, "months": None, "per_month": None, "total": total, "start": None,
         "supply_months": None, "pct_sold": None}
    measured = (not full) and res["snapshots"] >= 8 and not any(w.startswith("Skład oferty") for w in res.get("warnings", []))
    if inv.get("internal"):
        d = json.loads((ROOT / "data" / "internal" / "own_sales.json").read_text("utf-8")).get(inv["id"], {})
        ds = [x[2] for x in d.get("contracts", []) + d.get("reservations", []) if x[2]]
        start = date.fromisoformat(min(ds)) if ds else None
        t.update(kind="internal", sold=res["sold"]["count"], start=start.isoformat() if start else None)
        if start:
            t["months"] = round(months(start, last), 1)
            ws = max(start, last - timedelta(days=TEMPO_WINDOW))
            t["sold_w"] = sum(1 for c in d.get("contracts", []) if (not c[2]) or c[2] >= ws.isoformat())
            t["months_w"] = round(months(ws, last), 1)
    elif measured:
        a = max(date.fromisoformat(res["report_from"]), date.fromisoformat(res["data_since"]))
        ws = max(a, last - timedelta(days=TEMPO_WINDOW))
        t.update(kind="measured", sold=res["sold"]["count"], start=a.isoformat(), months=round(months(a, last), 1),
                 sold_w=sum(1 for d_ in res.get("_sold_dates", []) if d_ > ws.isoformat()), months_w=round(months(ws, last), 1))
    elif full and res.get("_ext_span") and (date.fromisoformat(res["_ext_span"][1]) - date.fromisoformat(res["_ext_span"][0])).days >= EXT_MIN_DAYS:
        # historia dostępności z portalu jest już dość długa: tempo mierzone w tym samym oknie 180 dni co reszta
        e0, e1 = date.fromisoformat(res["_ext_span"][0]), date.fromisoformat(res["_ext_span"][1])
        ws = max(e0, e1 - timedelta(days=TEMPO_WINDOW))
        t.update(kind="measured", sold=res["sold"]["count"], start=e0.isoformat(), months=round(months(e0, e1), 1),
                 sold_w=sum(x for d_, x in res["_ext_drops"] if d_ > ws.isoformat()), months_w=round(months(ws, e1), 1))
    elif not inv.get("no_estimate"):
        st = inv.get("sales_start") or meta.get("first_price")
        if total and st and avail is not None:
            start = date.fromisoformat(st)
            t.update(kind="estimated", sold=max(0, total - avail), start=st, months=round(months(start, max(last, date.today())), 1))
    if t["kind"] and t["months"] and t["sold"] is not None:
        if t.get("sold_w") is None:                      # szacunek: brak historii, średnia od startu sprzedaży
            t["sold_w"], t["months_w"] = t["sold"], t["months"]
        t["per_month"] = round(t["sold_w"] / t["months_w"], 1)
        if t["per_month"] > 0 and avail is not None:
            t["supply_months"] = round(avail / t["per_month"], 1)
        if total:
            pct = round(100 * max(0, total - avail) / total, 1)   # narastająco od startu sprzedaży (≈)
            # gdy "łącznie" = dostępne w pliku (sprzedane zniknęły z pliku), % nie ma sensu
            t["pct_sold"] = None if (pct == 0 and (t.get("sold") or 0) > 0) else pct
    res["tempo"] = t
    if inv.get("note"):
        res.setdefault("warnings", []).append(inv["note"])


def build_investment(inv):
    f = SNAP / f"{inv['id']}.json"
    base = {"id": inv["id"], "name": inv["name"], "developer": inv.get("developer"), "own": bool(inv.get("own")), "group": inv.get("group")}
    if not f.exists():
        return {**base, "status": "brak danych"}
    snaps = json.loads(f.read_text("utf-8"))
    snaps = {d: v for d, v in snaps.items() if v}
    if not snaps:
        return {**base, "status": "brak danych"}
    keep, dropped = clean(snaps)
    last = keep[-1]
    cur = snaps[last]
    res = {
        **base, "status": "ok",
        "data_since": keep[0], "last_date": last, "snapshots": len(keep), "dropped_snapshots": dropped,
        "available": stats(cur), "available_by_size": by_bucket(cur),
    }
    ledger = []          # [(data, jednostka)] sprzedaże netto (po odjęciu lokali, które wróciły do oferty)
    history = [{"date": keep[0], "available": len(snaps[keep[0]]), "avg_ppm2": wavg(snaps[keep[0]])}]
    added_total = returned_total = changed_steps = 0
    reprice_steps = []
    for a, b in zip(keep, keep[1:]):
        sold, added = diff(snaps[a], snaps[b])
        # masowa zmiana pliku (np. Lavie 9-16.09: 146 "sprzedanych" i 143 "dodanych" naraz, bo zmieniły się zaokrąglenia
        # metrażu i ceny) to nie sprzedaż: gdy w jednym kroku znika i pojawia się > 15 pozycji, parujemy je
        # po zbliżonym metrażu (±0,6 m²) i cenie m² (±5%) i pomijamy
        if len(sold) > 15 and len(added) > 15:
            left_added, ns = list(added), []
            for u in sorted(sold, key=lambda x: x[0]):
                best = None
                for k, v in enumerate(left_added):
                    if abs(v[0] - u[0]) <= 0.6 and abs(v[1] - u[1]) <= 0.05 * u[1]:
                        d_ = abs(v[0] - u[0]) + abs(v[1] - u[1]) / 1000
                        if best is None or d_ < best[0]: best = (d_, k)
                if best is not None: left_added.pop(best[1])
                else: ns.append(u)
            if len(sold) - len(ns) >= 0.7 * min(len(sold), len(added)):
                reprice_steps.append((b, len(sold) - len(ns)))
                sold, added = ns, left_added
        if sold or added:
            changed_steps += 1
        # lokal, który zniknął i w ciągu 60 dni wrócił (ta sama powierzchnia) = wycofanie/rezerwacja, nie sprzedaż
        new_added = []
        for u in added:
            hit = None
            for k in range(len(ledger) - 1, -1, -1):
                d0, v = ledger[k]
                dd_ = (date.fromisoformat(b) - date.fromisoformat(d0)).days
                # do 60 dni wystarczy ten sam metraż; w 61–180 dni wymagamy też zbliżonej ceny lokalu (±8%),
                # żeby nie mylić powrotu lokalu do oferty z nowym lokalem o takim samym metrażu
                if abs(v[0] - u[0]) < 0.011 and (dd_ <= 60 or (dd_ <= 180 and abs(v[2] - u[2]) <= 0.08 * v[2])):
                    hit = k
                    break
            if hit is None:
                new_added.append(u)
            else:
                ledger.pop(hit)
                returned_total += 1
        added_total += len(new_added)
        ledger += [(b, u) for u in sold]
        history.append({"date": b, "available": len(snaps[b]), "avg_ppm2": wavg(snaps[b]),
                        "sold": len(sold), "added": len(new_added)})
    ledger = [(d, u) for d, u in ledger if d >= REPORT_FROM]   # raport tylko od początku 2026
    res["report_from"] = max(keep[0], REPORT_FROM)
    monthly = defaultdict(lambda: {"count": 0, "area": 0.0, "value": 0.0})
    for d, u in ledger:
        m = monthly[d[:7]]
        m["count"] += 1
        m["area"] += u[0]
        m["value"] += u[0] * u[1]
    for h in history:
        h["sold_cum"] = sum(1 for d, _ in ledger if d <= h["date"])
    su = [u for _, u in ledger]
    res["sold"] = {**stats(su), "by_size": by_bucket(su), "added_to_offer": added_total, "returned_to_offer": returned_total}
    res["_sold_dates"] = [d for d, _ in ledger]
    cutoff = date.fromisoformat(last).toordinal() - 30
    res["sold_last_30d"] = sum(1 for d, _ in ledger if date.fromisoformat(d).toordinal() > cutoff)
    res["monthly"] = [{"month": m, "sold": v["count"],
                       "avg_ppm2": round(v["value"] / v["area"]) if v["area"] else None}
                      for m, v in sorted(monthly.items())]
    res["history"] = history
    warn = []
    if len(keep) < 2:
        warn.append("Jedna migawka – brak danych o sprzedaży (zbieramy od teraz).")
    if len(snaps[keep[-1]]) < 0.5 * len(snaps[keep[-2]]) if len(keep) > 1 else False:
        warn.append("Ostatni plik wygląda na niepełny – wyniki mogą być zaniżone.")
    if len(keep) >= 8 and changed_steps == 0:
        warn.append("Skład oferty nie zmienia się od początku danych – deweloper może nie usuwać sprzedanych lokali, więc sprzedaż może być niewidoczna.")
    for d_, n_ in (reprice_steps if not (inv.get('full_list') or inv.get('internal')) else []):
        warn.append(f"{d_}: masowa zmiana pozycji w pliku ({n_} lokali zniknęło i pojawiło się ponownie) – potraktowana jako zmiana cennika, nie sprzedaż.")
    if (date.today() - date.fromisoformat(last)).days > 21:
        warn.append("Dane starsze niż 3 tygodnie – deweloper mógł przestać publikować.")
    if inv.get("internal"):
        apply_internal(inv, res, cur, warn)
    elif inv.get("full_list"):
        apply_external(inv, res, warn)
    res["warnings"] = warn
    apply_verify(inv, res)
    sales_model(inv, res)
    for k_ in ("_sold_dates", "_ext_span", "_ext_drops"):
        res.pop(k_, None)
    return res


def quality_checks(items):
    """Kontrole jakości danych. Wynik trafia do logu budowania (::warning::) i do data/quality.txt, NIE na stronę."""
    out, today = [], date.today()
    try:
        asof = json.loads((ROOT / "data" / "internal" / "own_sales.json").read_text("utf-8")).get("as_of")
        if asof and (today - date.fromisoformat(asof)).days > 5:
            out.append(f"Wykazy własnych inwestycji (biuro) mają stan z {asof} – starsze niż 5 dni, sprawdź zadanie odczytu z dysku biura.")
    except Exception:
        pass
    ign = {x["id"]: set(x.get("quality_ignore", [])) for x in CFG["investments"]}   # znane, zaakceptowane odstępstwa
    for i in items:
        if i.get("status") != "ok":
            continue
        n, t, ig = i["name"], i.get("tempo") or {}, ign.get(i["id"], set())
        age = (today - date.fromisoformat(i["last_date"])).days
        if age > 10 and not i.get("internal") and "stale" not in ig:
            out.append(f"{n}: ostatni plik z {i['last_date']} ({age} dni temu) – deweloper przestał publikować lub pobieranie zawodzi.")
        if t.get("sold") and t.get("pct_sold") in (0, None) and t.get("kind") != "estimated" and "pct" not in ig:
            out.append(f"{n}: sprzedane {t['sold']}, a % sprzedane = {t.get('pct_sold')} – niespójna liczba lokali w inwestycji.")
        if t.get("total") and i["available"]["count"] > t["total"]:
            out.append(f"{n}: dostępnych {i['available']['count']} > lokali w inwestycji {t['total']} – popraw total_units.")
        for h in i.get("history", [])[-3:]:
            if h.get("sold", 0) > 15 or h.get("added", 0) > 15:
                out.append(f"{n}: skok w pliku {h['date']} (sprzedane {h.get('sold', 0)}, dodane {h.get('added', 0)}) – możliwa zmiana cennika, nie sprzedaż.")
    return out


def main():
    OUT.mkdir(exist_ok=True)
    items = [build_investment(i) for i in CFG["investments"]]
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "thresholds": {"small_max": SMALL, "medium_max": MEDIUM},
        "groups": CFG.get("groups", []),
        "investments": items,
    }
    q = quality_checks(items)
    (ROOT / "data" / "quality.txt").write_text(f"Kontrola jakości {date.today()}\n" + ("\n".join("- " + x for x in q) if q else "Bez uwag.") + "\n", "utf-8")
    for x in q:
        print("::warning::" + x)
    (OUT / "data.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), "utf-8")
    for i in items:
        if i["status"] != "ok":
            print(i["id"], i["status"]); continue
        print(f"{i['id']:22} od {i['data_since']} migawek {i['snapshots']:3} dostępne {i['available']['count']} "
              f"śr {i['available']['avg_ppm2']} sprzedane {i['sold']['count']} {i['warnings']}")


if __name__ == "__main__":
    main()
