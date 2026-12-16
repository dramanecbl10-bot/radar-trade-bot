#!/usr/bin/env python3
"""RADAR TRADE - essai en direct SANS ARGENT (signaux + suivi des resultats).

Methode testee : marteau / etoile filante, en forte volatilite, signaux de 9h a 22h (UTC).
Gain = 20 pips, perte = 32 pips, spread compte = 1 pip. Meme logique que le test historique.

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
TP_PIPS, SL_PIPS, SPREAD_PIPS = 20.0, 32.0, 1.0
RATIO, CTX, VOL_MIN = 2.0, 10, 0.5
WIN_START, WIN_END = 9, 22
BARS = 800
STATE_FILE = "etat_signaux.json"
HISTORY_FILE = "historique.csv"
LOT = "0,02"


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


def resolve(sig, keys, bars, now):
    """Regarde les bougies fermees depuis l'entree. Retourne 'gagne', 'perdu' ou None."""
    pip = pip_of(sig["pair"])
    s, tp, sl = SPREAD_PIPS * pip, TP_PIPS * pip, SL_PIPS * pip
    px = sig["ref_price"]
    for k, b in zip(keys, bars):
        if k < sig["entry_time"]:
            continue
        _, h, l, _ = b
        if sig["side"] == 1:
            hit_tp, hit_sl = h >= px + s + tp, l <= px + s - sl
        else:
            hit_tp, hit_sl = l <= px - s - tp, h >= px - s + sl
        if hit_sl:
            return "perdu", k
        if hit_tp:
            return "gagne", k
    return None, None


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
            w.writerow(["paire", "sens", "heure_signal_utc", "prix_ref", "resultat", "heure_fin_utc"])
        w.writerow(row)


def process_pair(sym, keys, bars, st, now, topic):
    """Retourne une liste de messages (titre, texte)."""
    out = []
    # 1) resultats des signaux ouverts
    still = []
    for sg in st["open"]:
        if sg["pair"] != sym:
            still.append(sg)
            continue
        res, when = resolve(sg, keys, bars, now)
        if res:
            log_history([sym, "ACHAT" if sg["side"] == 1 else "VENTE", sg["signal_time"],
                         fmt(sym, sg["ref_price"]), res, when])
            gain = "+20 pips (+1500 F)" if res == "gagne" else "-32 pips (-2400 F)"
            out.append((f"Resultat {sym}", f"{'GAGNE' if res == 'gagne' else 'PERDU'} : {sym} "
                        f"{'achat' if sg['side'] == 1 else 'vente'} du {sg['signal_time']} UTC. {gain}",
                        "white_check_mark" if res == "gagne" else "x"))
        else:
            still.append(sg)
    st["open"] = still
    # 2) nouveau signal
    if any(sg["pair"] == sym for sg in st["open"]):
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
    sg = {"pair": sym, "side": side, "signal_time": keys[i], "entry_time": entry_time, "ref_price": ref}
    st["open"].append(sg)
    delay = int((now - (parse(keys[i]) + dt.timedelta(minutes=30))).total_seconds() / 60)
    pip = pip_of(sym)
    s = SPREAD_PIPS * pip
    if side == 1:
        tp_px, sl_px = ref + s + TP_PIPS * pip, ref + s - SL_PIPS * pip
    else:
        tp_px, sl_px = ref - s - TP_PIPS * pip, ref - s + SL_PIPS * pip
    word = "ACHAT" if side == 1 else "VENTE"
    txt = (f"{word} {sym} (compte DEMO, lot {LOT})\n"
           f"Prix repere : {fmt(sym, ref)}\n"
           f"Gain : +{TP_PIPS:.0f} pips  (vers {fmt(sym, tp_px)})\n"
           f"Perte : -{SL_PIPS:.0f} pips  (vers {fmt(sym, sl_px)})\n"
           f"Regle les pips depuis TON prix d'ouverture.\n"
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
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        notify(topic, "Test RADAR TRADE",
               "Test : le robot fonctionne et les alertes arrivent sur ton telephone.", "bell")
        print("Message de test envoye (lancement manuel).")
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
