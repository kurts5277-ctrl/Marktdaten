"""Marktalarm per ntfy aufs iPhone. Läuft alle 15 Minuten während der US-Börsenzeit (GitHub Actions).
Eine Meldung je Ereignis: bei Stufenwechsel (Warnung, akut, Entwarnung) und eine Tagesbilanz nach Börsenschluss.
Stufen (eigene Richtwerte): Warnung ab S&P 500 -1 % oder Nasdaq 100 -1,5 % oder VIX 20; akut ab -2 % / -3 % / VIX 30."""
import json, os, sys, datetime as dt
import requests

SYMS = {"sp": "^GSPC", "nq": "^NDX", "vix": "^VIX"}
STATE = "data/alert_state.json"
COOLDOWN_MIN = 60


def ny_now():
    from zoneinfo import ZoneInfo
    return dt.datetime.now(ZoneInfo("America/New_York"))


def fetch():
    import yfinance as yf
    out = {}
    for k, s in SYMS.items():
        t = yf.Ticker(s)
        c = t.history(period="5d", interval="1d")["Close"].dropna()
        if len(c) < 2:
            raise RuntimeError(f"{s}: zu wenig Kurse")
        q = {"p": float(c.iloc[-1]), "prev": float(c.iloc[-2]), "date": c.index[-1].date().isoformat(), "h60": None}
        try:
            h = t.history(period="1d", interval="5m")["Close"].dropna()
            if len(h) >= 13:
                q["h60"] = (float(h.iloc[-1]) / float(h.iloc[-13]) - 1) * 100
        except Exception:
            pass
        q["day"] = (q["p"] / q["prev"] - 1) * 100
        out[k] = q
    return out


def vix_stufe(v):
    return 0 if v < 20 else 1 if v < 30 else 2


def price_level(sp, nq):
    if sp <= -2 or nq <= -3:
        return 2
    if sp <= -1 or nq <= -1.5:
        return 1
    return 0


def fz(v, d=1):
    return f"{v:+.{d}f}".replace(".", ",").replace("-", "−")


def fn(v, d=1):
    return f"{v:.{d}f}".replace(".", ",")


def lines(q):
    sp, nq, vx = q["sp"], q["nq"], q["vix"]
    out = [f"S&P 500 {fz(sp['day'])} %, Nasdaq 100 {fz(nq['day'])} % (heute)."]
    hs = [(n, x["h60"]) for n, x in (("S&P 500", sp), ("Nasdaq 100", nq)) if x.get("h60") is not None and abs(x["h60"]) >= 0.5]
    if hs:
        out.append("In der letzten Stunde: " + ", ".join(f"{n} {fz(h)} %" for n, h in hs) + ".")
    st = ["ruhig (unter 20)", "erhöht (20 bis 30)", "Stress (ab 30)"][vix_stufe(vx["p"])]
    out.append(f"VIX (Angstindex) {fn(vx['p'])}, {fz(vx['day'], 0)} % heute: {st}.")
    return out


def build(kind, q):
    base = lines(q)
    foot = "Marktinformation, keine Anlageberatung."
    if kind == 2:
        return ("🔴 Akute Verkaufswelle", base + ["Das ist ein deutlicher Rücksetzer, noch keine Entscheidung nötig: kein Kauf- oder Verkaufssignal.", foot], 4, ["rotating_light"])
    if kind == 1:
        return ("🟠 Marktwarnung", base + ["Auffällige Schwäche, noch kein Crash-Niveau. Nächste Stufe (akut): S&P 500 −2 %, Nasdaq 100 −3 % oder VIX 30.", foot], 3, ["warning"])
    if kind == 0:
        return ("🟢 Entwarnung", base + ["Die Werte liegen wieder unter den Warnschwellen.", foot], 2, ["white_check_mark"])
    return ("📊 Tagesbilanz", base + [foot], 2, ["bar_chart"])


def post(topic, title, msg, prio, tags):
    r = requests.post("https://ntfy.sh/", json={"topic": topic, "title": title, "message": msg, "priority": prio, "tags": tags}, timeout=30)
    r.raise_for_status()


def load_state():
    try:
        return json.load(open(STATE, encoding="utf-8"))
    except Exception:
        return {"lv_sent": 0, "last_sent": None, "summary_date": ""}


def decide(state, lv, now_utc):
    """Rückgabe: Meldungsart (2, 1, 0) oder None."""
    sent = state.get("lv_sent", 0)
    last = state.get("last_sent")
    mins = 1e9 if not last else (now_utc - dt.datetime.fromisoformat(last)).total_seconds() / 60
    if lv > sent:
        return lv if (lv == 2 or mins >= COOLDOWN_MIN) else None
    if lv == 0 and sent > 0:
        return 0 if mins >= 30 else None
    return None


def main():
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        print("NTFY_TOPIC fehlt: GitHub-Secret anlegen.")
        return 0
    if os.environ.get("NTFY_TEST", "").lower() == "true":
        post(topic, "✅ Testalarm", "Die Marktalarme funktionieren. Echte Meldungen kommen nur bei Stufenwechsel.", 3, ["white_check_mark"])
        print("Testalarm gesendet")
        return 0
    now = ny_now()
    m = now.hour * 60 + now.minute
    if now.weekday() >= 5:
        return 0
    live_window, sum_window = 9 * 60 + 25 <= m < 16 * 60 + 10, 16 * 60 + 10 <= m < 17 * 60 + 45
    if not (live_window or sum_window):
        return 0
    q = fetch()
    today = now.date().isoformat()
    if q["sp"]["date"] != today:
        print("Heute kein Handel oder noch keine Kurse:", q["sp"]["date"])
        return 0
    state = load_state()
    lv = max(price_level(q["sp"]["day"], q["nq"]["day"]), vix_stufe(q["vix"]["p"]))
    old = json.dumps(state, sort_keys=True)
    now_utc = now.astimezone(dt.timezone.utc)
    if live_window:
        kind = decide(state, lv, now_utc)
        if kind is not None:
            title, ls, prio, tags = build(kind, q)
            post(topic, title, "\n".join(ls), prio, tags)
            state.update({"lv_sent": kind if kind > 0 else 0, "last_sent": now_utc.isoformat(timespec="seconds")})
            print("gesendet:", title)
        elif lv < state.get("lv_sent", 0) and lv > 0:
            state["lv_sent"] = lv  # Teilentspannung still merken
    elif state.get("summary_date") != today:
        title, ls, prio, tags = build("summary", q)
        post(topic, title, "\n".join(ls), prio, tags)
        state["summary_date"] = today
        print("gesendet:", title)
    if json.dumps(state, sort_keys=True) != old:
        os.makedirs("data", exist_ok=True)
        json.dump(state, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print("FEHLER:", e, file=sys.stderr)
        sys.exit(1)