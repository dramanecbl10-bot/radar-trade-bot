#!/usr/bin/env python3
"""RADAR TRADE - essai en direct SANS ARGENT (signaux + suivi des resultats).

Methode testee : marteau / etoile filante, en forte volatilite, signaux de 9h a 22h (UTC).
Objectifs 15 / 30 / 45 pips (3 parts egales), perte 60 pips (stop fixe), spread compte = 1 pip.
Meme logique que le test historique.

Secrets lus dans l'environnement (jamais affiches) :
  TWELVE_DATA_KEY  cle Twelve Data
  NTFY_TOPIC       nom (secret) du canal de notification ntfy.sh
"""
import csv
import datetime as dt
import json
import os
import sys
import time
import urllib.parse
import urllib.request

PAIRS = ["EUR/USD", "GBP/USD", "USD/JPY", "USD/CHF", "AUD/USD", "USD/CAD", "NZD/USD"]
TPS = (15, 30, 45)
SL_PIPS, SPREAD_PIPS = 60, 1.0
RATIO, CTX, VOL_MIN = 2.0, 10, 0.5
WIN_START, WIN_END = 9, 22
BARS = 800
STATE_FILE = "etat_signaux.json"
HISTORY_FILE = "historique.csv"


def pip_of(sym):
    return 0.01 if "JPY" in sym else 0.0001


def fmt(sym, x):
    return f"{x:.3f}" if "JPY" in sym else f"{x:.5f}"


# ---------------------------------------------------------------- donnees
def fetch_bars(sym, key):
    params = {"symbol": sym, "interval": "30min", "outputsize": str(BARS), "timezone": "UTC", "apikey": key}
    url = "https://api.twelvedata.com/time_series?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=60) as r:
        data = json.loads(r.read().decode())
    if data.get("status") == "error" or "values" not in data:
        raise RuntimeError(str(data.get("message", "reponse vide"))[:150])
    rows = sorted(data["values"], key=lambda v: v["datetime"])
    keys = [v["datetime"] for v in rows]
    bars = [(float(v["open"]), float(v["high"]), float(v["low"]), float(v["close"])) for v in rows]
    return keys, bars


def parse(k):
    return dt.datetime.strptime(k, "%Y-%m-%d %H:%M:%S")


def closed_only(keys, bars, now):
    """Retire la bougie en cours de formation (pas encore fermee)."""
    if keys and parse(keys[-1]) + dt.timedelta(minutes=30) > now:
        return keys[:-1], bars[:-1]
    return keys, bars


# ------------------------------------------------------------- signaux
def atr_last(bars, i, n=14):
    s = 0.0
    for k in range(i - n + 1, i + 1):
        h, l, pc = bars[k][1], bars[k][2], bars[k - 1][3]
        s += max(h - l, abs(h - pc), abs(l - pc))
    return s / n


def signal_at(bars, keys, i):
    """+1 achat, -1 vente, 0 rien, pour la bougie fermee i (meme regles que le test)."""
    if i < 520 + 1:
        return 0
    hour = int(keys[i][11:13])
    if not (WIN_START <= hour < WIN_END):
        return 0
    a_now = atr_last(bars, i)
    older = [atr_last(bars, k) for k in range(i - 500, i)]
    rank = sum(1 for x in older if x < a_now) / 500
    if rank < VOL_MIN:
        return 0
    o, h, l, c = bars[i]
    body, R = abs(c - o), h - l
    if R <= 0 or body <= 0:
        return 0
    lw, uw = min(o, c) - l, h - max(o, c)
    low_ctx = l <= min(b[2] for b in bars[i - CTX:i])
    high_ctx = h >= max(b[1] for b in bars[i - CTX:i])
    if lw >= RATIO * body and uw <= 0.5 * body and low_ctx:
        return 1
    if uw >= RATIO * body and lw <= 0.5 * body and high_ctx:
        return -1
    return 0


def advance(sg, keys, bars):
    """Fait avancer un signal ouvert avec les bougies fermees depuis le dernier controle.
    Meme logique que le test : stop verifie d'abord (cas prudent), puis les objectifs."""
    pip = pip_of(sg["pair"])
    s = SPREAD_PIPS * pip
    px = sg["ref_price"]
    parts = sg["parts"]
    events = []
    for k_, b in zip(keys, bars):
        if k_ < sg["entry_time"] or k_ <= sg.get("last_checked", ""):
            continue
        _, h, l, _ = b
        if sg["side"] == 1:
            stop_hit = l <= px + s - SL_PIPS * pip
        else:
            stop_hit = h >= px - s + SL_PIPS * pip
        sg["last_checked"] = k_
        if stop_hit:
            for k in range(3):
                if parts[k] is None:
                    parts[k] = -float(SL_PIPS)
            events.append(("stop", k_))
            sg["end_time"] = k_
            break
        for k in range(3):
            if parts[k] is None:
                if sg["side"] == 1:
                    hit = h >= px + s + TPS[k] * pip
                else:
                    hit = l <= px - s - TPS[k] * pip
                if hit:
                    parts[k] = float(TPS[k])
                    events.append((f"tp{k + 1}", k_))
        if all(p is not None for p in parts):
            sg["end_time"] = k_
            break
    return events


# ------------------------------------------------------------ notification
def notify(topic, title, body, tags="chart_with_upwards_trend", priority="default"):
    if not topic:
        print("(pas de canal ntfy configure) " + title)
        return
    req = urllib.request.Request(
        "https://ntfy.sh/" + topic, data=body.encode("utf-8"),
        headers={"Title": title, "Tags": tags, "Priority": priority})
    try:
        urllib.request.urlopen(req, timeout=30).read()
    except Exception as e:  # noqa
        print(f"notification impossible ({type(e).__name__})")


# -------------------------------------------------------------- etat
def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"open": [], "seen": []}


def save_state(st):
    st["seen"] = st["seen"][-500:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)


def log_history(row):
    new = not os.path.exists(HISTORY_FILE)
    with open(HISTORY_FILE, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["paire", "sens", "heure_signal_utc", "prix_ref", "tp1", "tp2", "tp3", "stop_touche", "pips_moyens", "heure_fin_utc"])
        w.writerow(row)


def process_pair(sym, keys, bars, st, now, topic):
    """Retourne une liste de messages (titre, texte, tags)."""
    out = []
    just_closed = False
    # 1) suivi des signaux ouverts
    still = []
    for sg in st["open"]:
        if sg["pair"] != sym:
            still.append(sg)
            continue
        evs = advance(sg, keys, bars)
        side_txt = "achat" if sg["side"] == 1 else "vente"
        for name, when in evs:
            if name == "stop":
                left = [i + 1 for i, p in enumerate(sg["parts"]) if p is not None and p < 0]
                out.append((f"Stop {sym}", f"STOP touche : {sym} {side_txt} du {sg['signal_time']} UTC. "
                            f"-{SL_PIPS} pips sur les parts restantes.", "x"))
            else:
                k = int(name[2]) - 1
                out.append((f"{name.upper()} {sym}", f"{name.upper()} atteint : {sym} {side_txt} du "
                            f"{sg['signal_time']} UTC (+{TPS[k]} pips).", "white_check_mark"))
        if "end_time" in sg:
            if sg["end_time"] == keys[-1]:
                just_closed = True
            p = sg["parts"]
            log_history([sym, "ACHAT" if sg["side"] == 1 else "VENTE", sg["signal_time"],
                         fmt(sym, sg["ref_price"]),
                         "oui" if p[0] > 0 else "non", "oui" if p[1] > 0 else "non", "oui" if p[2] > 0 else "non",
                         "oui" if min(p) < 0 else "non", f"{sum(p) / 3:.1f}", sg["end_time"]])
        else:
            still.append(sg)
    st["open"] = still
    # 2) nouveau signal (pas sur la bougie meme ou la position precedente vient de se fermer)
    if just_closed or any(sg["pair"] == sym for sg in st["open"]):
        return out
    i = len(bars) - 1
    side = signal_at(bars, keys, i)
    if side == 0:
        return out
    sid = f"{sym}|{keys[i]}"
    if sid in st["seen"]:
        return out
    st["seen"].append(sid)
    entry_time = (parse(keys[i]) + dt.timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
    ref = bars[i][3]                       # prix de reference = cloture de la bougie du signal
    sg = {"pair": sym, "side": side, "signal_time": keys[i], "entry_time": entry_time,
          "ref_price": ref, "parts": [None, None, None]}
    st["open"].append(sg)
    delay = int((now - (parse(keys[i]) + dt.timedelta(minutes=30))).total_seconds() / 60)
    pip = pip_of(sym)
    s = SPREAD_PIPS * pip
    sgn = 1 if side == 1 else -1
    tps_px = [ref + sgn * (s + tp * pip) for tp in TPS]
    sl_px = ref + sgn * (s - SL_PIPS * pip)
    word = "ACHAT" if side == 1 else "VENTE"
    txt = (f"{word} {sym} (compte DEMO)\n"
           f"Prix repere : {fmt(sym, ref)}\n"
           f"TP1 : +{TPS[0]} pips (vers {fmt(sym, tps_px[0])})\n"
           f"TP2 : +{TPS[1]} pips (vers {fmt(sym, tps_px[1])})\n"
           f"TP3 : +{TPS[2]} pips (vers {fmt(sym, tps_px[2])})\n"
           f"STOP : -{SL_PIPS} pips (vers {fmt(sym, sl_px)})\n"
           f"Regle les pips depuis TON prix d'ouverture. Tu choisis ton lot.\n"
           f"Signal de la bougie {keys[i][11:16]} UTC, envoye avec {max(delay, 0)} min de retard.")
    out.append((f"Signal {sym}", txt, "chart_with_upwards_trend" if side == 1 else "chart_with_downwards_trend"))
    return out


def main():
    key = os.environ.get("TWELVE_DATA_KEY", "").strip()
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not key:
        print("Cle TWELVE_DATA_KEY absente.")
        sys.exit(1)
    now = dt.datetime.utcnow()
    if os.environ.get("SEND_TEST", "").strip().lower() == "true":
        notify(topic, "Test RADAR TRADE",
               "Test : le robot fonctionne et les alertes arrivent sur ton telephone.", "bell")
        print("Message de test envoye (lancement manuel avec test).")
    if now.weekday() >= 5:
        print("Week-end : rien a faire.")
        return
    st = load_state()
    sent = 0
    for n, sym in enumerate(PAIRS):
        try:
            keys, bars = fetch_bars(sym, key)
        except Exception as e:  # noqa
            print(f"{sym}: donnees indisponibles ({str(e)[:100]})")
            continue
        keys, bars = closed_only(keys, bars, now)
        if len(bars) < 600:
            print(f"{sym}: pas assez de bougies ({len(bars)})")
            continue
        for title, text, tags in process_pair(sym, keys, bars, st, now, topic):
            print(title + " : " + text.replace("\n", " | "))
            notify(topic, title, text, tags)
            sent += 1
        if n < len(PAIRS) - 1:
            time.sleep(10)                 # limite gratuite : 8 requetes par minute (ici 6 par minute)
    save_state(st)
    print(f"Termine. {sent} message(s). {len(st['open'])} signal(aux) ouvert(s).")


if __name__ == "__main__":
    main()
