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
BAD = ("change", "chg", "pct", "trader", "spread", "conc", "old", "net")


def find_key(keys, side):
    """Spalte mit den Positionen der Leveraged Funds. Heißt je nach Datensatz ...positions_long oder ...positions_long_all."""
    cand = [k for k in keys if "lev" in k.lower() and side in k.lower() and not any(b in k.lower() for b in BAD)]
    cand.sort(key=lambda k: (0 if "positions" in k.lower() else 1, len(k)))
    return cand[0] if cand else None


def date_of(row):
    for k in ("report_date_as_yyyy_mm_dd", "report_date_as_mm_dd_yyyy", "as_of_date_in_form_yyyy_mm_dd"):
        v = row.get(k)
        if v:
            v = str(v)
            if "/" in v:
                m, d, y = v[:10].split("/")
                return f"{y}-{m}-{d}"
            return v[:10]
    raise ValueError("Datumsspalte nicht gefunden")


def fetch_rows(ds, pattern):
    r = requests.get(API.format(ds), params={"$where": f"upper(market_and_exchange_names) like '%{pattern}%'",
                                              "$order": "report_date_as_yyyy_mm_dd DESC", "$limit": "3000"}, headers=UA, timeout=60)
    r.raise_for_status()
    return r.json()


def series(rows):
    if not rows:
        raise ValueError("keine Zeilen")
    # Gleicher Kontrakt = gleicher CFTC-Code, auch wenn er umbenannt wurde (sonst landet man bei alten, eingestellten Namen)
    # Micro-Kontrakte (ein Zehntel der Größe) gehören nicht in die Auswertung
    rows = [x for x in rows if "MICRO" not in x.get("market_and_exchange_names", "").upper()] or rows
    by = {}
    for x in rows:
        by.setdefault(x.get("cftc_contract_market_code") or x.get("market_and_exchange_names", "?"), []).append(x)
    neueste = max(date_of(x) for x in rows)
    grenze = (dt.date.fromisoformat(neueste) - dt.timedelta(days=21)).isoformat()
    aktuell = [v for v in by.values() if max(date_of(x) for x in v) >= grenze]  # nur noch gehandelte Kontrakte
    rs = max(aktuell, key=len)
    name = max(rs, key=date_of).get("market_and_exchange_names", "?")
    keys = list(rs[0].keys())
    lk, sk = find_key(keys, "long"), find_key(keys, "short")
    if not lk or not sk:
        vorhanden = ", ".join(k for k in keys if "lev" in k.lower())[:90]
        raise ValueError(f"Spalten für Leveraged Funds nicht gefunden (vorhanden: {vorhanden or 'keine'})")
    pts = sorted({(date_of(x), int(float(x[lk])) - int(float(x[sk]))) for x in rs})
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
            if age < 6 and old.get("maerkte") and old.get("v") == 2:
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
                last = f"{name}: {str(e)[:160]}"
        if last:
            errs.append(last)
    if not out and os.path.exists(path):
        try:
            if json.load(open(path, encoding="utf-8")).get("maerkte"):
                print("keine neuen Daten, alte Datei bleibt:", errs)
                return 0
        except Exception:
            pass
    os.makedirs("data", exist_ok=True)
    json.dump({"v": 2, "erzeugt_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "maerkte": out, "fehler": errs},
              open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print("cot.json:", [m["id"] for m in out], "Fehler:", errs)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print("FEHLER:", e, file=sys.stderr)
        sys.exit(1)
