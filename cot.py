"""Hedgefonds-Positionierung aus dem CFTC-Bericht "Traders in Financial Futures" (Gruppe Leveraged Funds),
Index-Futures von Nasdaq 100, S&P 500 und Dow Jones. Wöchentlich (Stand Dienstag, veröffentlicht Freitag).
Schreibt data/cot.json mit Netto-Position, 6-Wochen-Veränderung und Z-Wert (gegen die letzten 3 Jahre)."""
import json, os, sys, statistics as st, datetime as dt
import requests

API = "https://publicreporting.cftc.gov/resource/{}.json"
DATASETS = ["gpe5-46if", "yw9f-hn96"]  # Futures only, danach Futures+Optionen kombiniert
MARKETS = [("ndx", "Nasdaq 100 (E-mini)", "NASDAQ MINI"), ("sp500", "S&P 500 (E-mini)", "E-MINI S&P 500"), ("dow", "Dow Jones (E-mini)", "DJIA")]
WIN = 156  # Wochen für den Z-Wert (3 Jahre)
UA = {"User-Agent": "Mozilla/5.0 (Marktdaten)"}


def pick(keys, *needles, bad=("change", "pct", "traders", "spread", "conc")):
    for k in keys:
        lk = k.lower()
        if all(n in lk for n in needles) and not any(b in lk for b in bad):
            return k
    return None


def fetch_rows(ds, pattern):
    r = requests.get(API.format(ds), params={"$where": f"upper(market_and_exchange_names) like '%{pattern}%'",
                                              "$order": "report_date_as_yyyy_mm_dd DESC", "$limit": "1500"}, headers=UA, timeout=60)
    r.raise_for_status()
    return r.json()


def series(rows):
    if not rows:
        raise ValueError("keine Zeilen")
    by = {}
    for x in rows:
        by.setdefault(x.get("market_and_exchange_names", "?"), []).append(x)
    name = max(by, key=lambda n: len(by[n]))  # Kontrakt mit der längsten Historie
    rs = by[name]
    keys = list(rs[0].keys())
    lk, sk = pick(keys, "lev_money", "long", "all"), pick(keys, "lev_money", "short", "all")
    if not lk or not sk:
        raise ValueError("Spalten für Leveraged Funds nicht gefunden")
    pts = sorted({(x["report_date_as_yyyy_mm_dd"][:10], int(float(x[lk])) - int(float(x[sk]))) for x in rs})
    return name, pts


def stats(pts):
    net = [n for _, n in pts]
    if len(net) < WIN + 10:
        raise ValueError(f"zu wenig Wochen ({len(net)})")
    ch = [None] * 6 + [net[i] - net[i - 6] for i in range(6, len(net))]
    zs = []
    for i in range(len(net)):
        w = [c for c in ch[max(0, i - WIN + 1):i + 1] if c is not None]
        if ch[i] is None or len(w) < 52 or st.pstdev(w) == 0:
            zs.append(None)
        else:
            zs.append((ch[i] - st.fmean(w)) / st.pstdev(w))
    wn = net[-WIN:]
    zn = (net[-1] - st.fmean(wn)) / st.pstdev(wn) if st.pstdev(wn) else None
    return {"stand": pts[-1][0], "net": net[-1], "net_6w": ch[-1], "z_6w": None if zs[-1] is None else round(zs[-1], 2),
            "z_net": None if zn is None else round(zn, 2),
            "verlauf": [{"d": pts[i][0], "z": round(zs[i], 2)} for i in range(len(pts) - 104, len(pts)) if zs[i] is not None]}


def main():
    path = "data/cot.json"
    if os.path.exists(path):
        try:
            old = json.load(open(path, encoding="utf-8"))
            age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(old["erzeugt_utc"])).total_seconds() / 3600
            if age < 6 and old.get("maerkte"):
                print("cot.json ist frisch, übersprungen")
                return 0
        except Exception:
            pass
    out, errs = [], []
    for uid, name, pat in MARKETS:
        last = None
        for ds in DATASETS:
            try:
                n, pts = series(fetch_rows(ds, pat))
                s = stats(pts)
                s.update({"id": uid, "name": name, "kontrakt": n, "quelle": ds})
                out.append(s)
                last = None
                break
            except Exception as e:
                last = f"{name}: {str(e)[:80]}"
        if last:
            errs.append(last)
    if not out and os.path.exists(path):
        print("keine neuen Daten, alte Datei bleibt:", errs)
        return 0
    os.makedirs("data", exist_ok=True)
    json.dump({"erzeugt_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "maerkte": out, "fehler": errs},
              open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print("cot.json:", [m["id"] for m in out], "Fehler:", errs)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print("FEHLER:", e, file=sys.stderr)
        sys.exit(1)