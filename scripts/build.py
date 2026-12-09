#!/usr/bin/env python3
"""Buduje site/data.json ze snapshotów data/snapshots/<id>.json.

Snapshot: {data: [[powierzchnia, cena_m2, cena_całkowita], ...]} = lokale dostępne w ofercie.
Sprzedaż = lokal, który zniknął z oferty między dwoma kolejnymi snapshotami
(dopasowanie po powierzchni, bo ID w plikach deweloperów bywają niestabilne).
"""
import json, statistics
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config" / "investments.json").read_text("utf-8"))
SMALL = CFG["size_thresholds_m2"]["small_max"]
MEDIUM = CFG["size_thresholds_m2"]["medium_max"]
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


def build_investment(inv):
    f = SNAP / f"{inv['id']}.json"
    base = {"id": inv["id"], "name": inv["name"], "developer": inv.get("developer"), "own": bool(inv.get("own"))}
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
    sold_all, monthly = [], defaultdict(lambda: {"count": 0, "area": 0.0, "value": 0.0})
    history = [{"date": keep[0], "available": len(snaps[keep[0]]), "avg_ppm2": wavg(snaps[keep[0]])}]
    added_total = 0
    for a, b in zip(keep, keep[1:]):
        sold, added = diff(snaps[a], snaps[b])
        added_total += len(added)
        m = b[:7]
        for u in sold:
            monthly[m]["count"] += 1
            monthly[m]["area"] += u[0]
            monthly[m]["value"] += u[0] * u[1]
        sold_all += [(b, u) for u in sold]
        history.append({"date": b, "available": len(snaps[b]), "avg_ppm2": wavg(snaps[b]),
                        "sold": len(sold), "added": len(added)})
    su = [u for _, u in sold_all]
    res["sold"] = {**stats(su), "by_size": by_bucket(su), "added_to_offer": added_total}
    cutoff = date.fromisoformat(last).toordinal() - 30
    r30 = [u for d, u in sold_all if date.fromisoformat(d).toordinal() > cutoff]
    res["sold_last_30d"] = len(r30)
    res["monthly"] = [{"month": m, "sold": v["count"],
                       "avg_ppm2": round(v["value"] / v["area"]) if v["area"] else None}
                      for m, v in sorted(monthly.items())]
    res["history"] = history
    warn = []
    if len(keep) < 2:
        warn.append("Jedna migawka – brak danych o sprzedaży (zbieramy od teraz).")
    if len(snaps[keep[-1]]) < 0.5 * len(snaps[keep[-2]]) if len(keep) > 1 else False:
        warn.append("Ostatni plik wygląda na niepełny – wyniki mogą być zaniżone.")
    if (date.today() - date.fromisoformat(last)).days > 21:
        warn.append("Dane starsze niż 3 tygodnie – deweloper mógł przestać publikować.")
    res["warnings"] = warn
    return res


def main():
    OUT.mkdir(exist_ok=True)
    items = [build_investment(i) for i in CFG["investments"]]
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "thresholds": {"small_max": SMALL, "medium_max": MEDIUM},
        "investments": items,
    }
    (OUT / "data.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), "utf-8")
    for i in items:
        if i["status"] != "ok":
            print(i["id"], i["status"]); continue
        print(f"{i['id']:22} od {i['data_since']} migawek {i['snapshots']:3} dostępne {i['available']['count']:4} "
              f"śr {i['available']['avg_ppm2']} sprzedane {i['sold']['count']:4} {i['warnings']}")


if __name__ == "__main__":
    main()
