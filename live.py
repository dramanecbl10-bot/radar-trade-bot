#!/usr/bin/env python3
"""RADAR TRADE - essai en direct SANS ARGENT (signaux + suivi des resultats).

Methode testee : marteau / etoile filante, en forte volatilite, signaux de 9h a 22h (UTC).
Objectifs 15 / 30 / 45 pips (3 parts egales), perte 60 pips (stop fixe), spread compte = 1 pip.
Meme logique que le test historique.

Regles de cloture d'un signal (comptees en heures de marche ouvert) :
  - TP3 atteint : SUCCES immediat.
  - stop touche : ECHEC immediat (parts restantes a -60 pips).
  - a 24 h : si au moins un TP a ete atteint (stop non touche) -> SUCCES, le reste est ferme au prix du marche.
  - a 24 h sans aucun TP ni stop : le signal continue 24 h de plus ; a 48 h -> NEUTRE (ferme au prix du marche).
  - si un TP est atteint pendant ces 24 h supplementaires -> SUCCES, ferme au prix du marche.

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
H1, H2 = 24, 48                   # heures de marche : 1re cloture, cloture finale
HISTORY_HEAD = ["paire", "sens", "heure_signal_utc", "prix_ref", "tp1", "tp2", "tp3", "stop_touche",
                "pips_moyens", "heure_fin_utc", "statut", "cloture"]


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


# ----------------------------------------------------- heures de marche
def market_open(t):
    """Forex : ferme du vendredi 22h au dimanche 22h (UTC)."""
    wd = t.weekday()
    if wd == 5:
        return False
    if wd == 4 and t.hour >= 22:
        return False
    if wd == 6 and t.hour < 22:
        return False
    return True


def add_market_hours(start, hours):
    """Ajoute des heures de marche ouvert (le week-end ne compte pas)."""
    t, left = start, hours * 60
    while left > 0:
        if market_open(t):
            left -= 30
        t += dt.timedelta(minutes=30)
    return t


def ensure_deadlines(sg):
    if "d1" not in sg or "d2" not in sg:
        e = parse(sg["entry_time"])
        sg["d1"] = add_market_hours(e, H1).strftime("%Y-%m-%d %H:%M:%S")
        sg["d2"] = add_market_hours(e, H2).strftime("%Y-%m-%d %H:%M:%S")


def market_pips(sg, close_px):
    """Gain (ou perte) en pips d'une position fermee au prix du marche, spread compte."""
    sgn = 1 if sg["side"] == 1 else -1
    return sgn * (close_px - sg["ref_price"]) / pip_of(sg["pair"]) - SPREAD_PIPS


def advance(sg, keys, bars):
    """Fait avancer un signal ouvert avec les bougies fermees depuis le dernier controle.
    Meme logique que le test : stop verifie d'abord (cas prudent), puis les objectifs."""
    pip = pip_of(sg["pair"])
    s = SPREAD_PIPS * pip
    px = sg["ref_price"]
    parts = sg["parts"]
    events = []
    ensure_deadlines(sg)
    for k_, b in zip(keys, bars):
        if k_ < sg["entry_time"] or k_ <= sg.get("last_checked", ""):
            continue
        _, h, l, c = b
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
            sg["statut"], sg["cloture"] = "echec", "stop"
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
            sg["statut"], sg["cloture"] = "succes", "tp3"
            break
        bar_end = (parse(k_) + dt.timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
        hit_any = any(p is not None and p > 0 for p in parts)
        if (bar_end >= sg["d1"] and hit_any) or bar_end >= sg["d2"]:
            mp = market_pips(sg, c)          # le reste est ferme au prix du marche
            for k in range(3):
                if parts[k] is None:
                    parts[k] = round(mp, 1)
            sg["end_time"] = k_
            sg["statut"], sg["cloture"] = ("succes", "24h") if hit_any else ("neutre", "48h")
            events.append(("close", k_))
            break
    return events


# ------------------------------------------------------------ notification
# --------------------------------------------------- alertes dans l'application (push)
SB_URL = "https://kaucvlymoxpvkaalxqcf.supabase.co"
SB_KEY = "sb_publishable_Hz1oB34u2DLlbmW2sAx71A_SmqoHe6o"   # cle publique (visible dans l'app)
VAPID_SUB = "https://dramanecbl10-bot.github.io/radar-trade-bot/"
_PUSH = {"subs": None}


def _rpc(name, payload):
    req = urllib.request.Request(
        SB_URL + "/rest/v1/rpc/" + name, data=json.dumps(payload).encode("utf-8"),
        headers={"apikey": SB_KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8") or "null")


def push_send(title, body):
    """Envoie l'alerte aux telephones abonnes. Ne fait jamais planter le robot."""
    secret = os.environ.get("TRADE_PUSH_SECRET", "").strip()
    priv = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    if not secret or not priv:
        return 0
    try:
        from pywebpush import webpush, WebPushException
    except Exception:  # noqa
        print("push: module pywebpush absent")
        return 0
    try:
        if _PUSH["subs"] is None:
            _PUSH["subs"] = _rpc("get_trade_push_subscriptions", {"p_secret": secret}) or []
    except Exception as e:  # noqa
        print(f"push: liste des abonnes indisponible ({type(e).__name__})")
        return 0
    data = json.dumps({"title": title, "body": body[:300], "tag": "radar-trade"}, ensure_ascii=False)
    ok = dead = fail = 0
    for sub in list(_PUSH["subs"]):
        try:
            webpush(subscription_info=sub, data=data, vapid_private_key=priv,
                    vapid_claims={"sub": VAPID_SUB}, ttl=3600, headers={"Urgency": "high"})
            ok += 1
        except WebPushException as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code in (404, 410):
                dead += 1
                try:
                    _rpc("remove_trade_push", {"p_secret": secret, "p_endpoint": sub.get("endpoint", "")})
                except Exception:  # noqa
                    pass
                _PUSH["subs"].remove(sub)
            else:
                fail += 1
                try:
                    txt = (e.response.text or "")[:150].replace("\n", " ") if e.response is not None else ""
                except Exception:  # noqa
                    txt = ""
                print(f"push: refus du service (code {code}) {txt}")
        except Exception as e:  # noqa
            fail += 1
            print(f"push: erreur d'envoi ({type(e).__name__}) {str(e)[:150]}")
    print(f"push: {ok} envoye(s), {dead} supprime(s), {fail} echec(s)")
    return ok


# ------------------------------------------------------------ notification
def notify(topic, title, body, tags="chart_with_upwards_trend", priority="default"):
    try:
        push_send(title, body)
    except Exception as e:  # noqa
        print(f"push impossible ({type(e).__name__})")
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


def migrate_history():
    """Ajoute les colonnes statut / cloture aux anciennes lignes (sans rien perdre)."""
    if not os.path.exists(HISTORY_FILE):
        return
    with open(HISTORY_FILE, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    if not rows or "statut" in rows[0]:
        return
    out = [HISTORY_HEAD]
    for r in rows[1:]:
        if len(r) < 10:
            continue
        stop, tp1, tp3 = r[7] == "oui", r[4] == "oui", r[6] == "oui"
        statut = "echec" if stop else ("succes" if tp1 else "neutre")
        cloture = "stop" if stop else ("tp3" if tp3 else "ancien")
        out.append(r[:10] + [statut, cloture])
    with open(HISTORY_FILE, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(out)


def log_history(row):
    migrate_history()
    new = not os.path.exists(HISTORY_FILE)
    with open(HISTORY_FILE, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(HISTORY_HEAD)
        w.writerow(row)


# --------------------------------------------------------- bilans du jour
def day_bucket(st, now):
    d = now.strftime("%Y-%m-%d")
    j = st.get("jour")
    if not j or j.get("date") != d:
        j = {"date": d, "signaux": 0, "tp1": 0, "tp2": 0, "tp3": 0, "stops": 0,
             "succes": 0, "echec": 0, "neutre": 0, "pips": 0.0}
        st["jour"] = j
    return j


def summary_text(st, now):
    j = day_bucket(st, now)
    lines = [f"Bilan du {now.strftime('%d/%m/%Y')} (compte DEMO)",
             f"Signaux du jour : {j['signaux']}",
             f"Objectifs : TP1 {j['tp1']} | TP2 {j['tp2']} | TP3 {j['tp3']} | stops {j['stops']}",
             f"Signaux fermes aujourd'hui : {j['succes']} succes, {j['echec']} echec(s), {j['neutre']} neutre(s)"
             f" ({j['pips']:+.1f} pips moyens cumules)",
             f"Signaux encore en cours : {len(st['open'])}"]
    for sg in st["open"]:
        locked = sum(p for p in sg["parts"] if p is not None)
        closed = sum(1 for p in sg["parts"] if p is not None)
        lines.append(f"  - {sg['pair']} {'achat' if sg['side'] == 1 else 'vente'} : {closed}/3 positions fermees, "
                     f"{locked:+.0f} pips verrouilles")
    lines.append("Rappel : essai en compte DEMO, pas un conseil financier.")
    return "\n".join(lines)


def week_text(now):
    if not os.path.exists(HISTORY_FILE):
        return None
    iso = now.isocalendar()[:2]
    rows = []
    with open(HISTORY_FILE, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                if parse(r["heure_fin_utc"]).isocalendar()[:2] == iso:
                    rows.append(r)
            except (KeyError, ValueError):
                pass
    n = len(rows)
    if n == 0:
        return f"Semaine {iso[1]} : aucun signal ferme cette semaine."
    st_ = lambda k: sum(1 for r in rows if r.get("statut") == k)
    tp = lambda k: sum(1 for r in rows if r.get(k) == "oui")
    pips = sum(float(r["pips_moyens"]) for r in rows)
    return "\n".join([
        f"Rapport de la semaine {iso[1]} (compte DEMO)",
        f"Signaux fermes : {n} -> {st_('succes')} succes, {st_('echec')} echec(s), {st_('neutre')} neutre(s)",
        f"TP1 atteint : {tp('tp1')}/{n} | TP2 : {tp('tp2')}/{n} | TP3 : {tp('tp3')}/{n} | stops : {tp('stop_touche')}/{n}",
        f"Pips moyens cumules : {pips:+.1f}",
        "Test passe pour comparer : TP1 atteint ~83 %, perte totale ~17 %.",
        "Attention : avec si peu de signaux, aucune conclusion fiable (il en faut au moins 100)."])


def maybe_summaries(st, now, topic):
    if now.weekday() >= 5 or now.hour < WIN_END:
        return 0
    sent = 0
    today = now.strftime("%Y-%m-%d")
    if st.get("resume_date") != today:
        st["resume_date"] = today
        notify(topic, "Bilan du jour RADAR TRADE", summary_text(st, now), "bar_chart", "low")
        sent += 1
    wk = "%d-W%02d" % now.isocalendar()[:2]
    if now.weekday() == 4 and st.get("hebdo") != wk:
        txt = week_text(now)
        if txt:
            st["hebdo"] = wk
            notify(topic, "Rapport de la semaine RADAR TRADE", txt, "memo", "default")
            sent += 1
    return sent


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
        jr = day_bucket(st, now)
        for name, when in evs:
            moy = sum(p for p in sg["parts"] if p is not None) / 3
            if name == "stop":
                jr["stops"] += 1
                done = [p for p in sg["parts"] if p is not None and p > 0]
                out.append((f"STOP touche {sym}",
                            f"STOP touche : {sym} {side_txt} du {sg['signal_time']} UTC.\n"
                            f"Resultat : ECHEC ({moy:+.1f} pips en moyenne sur les 3 positions).\n"
                            f"Positions deja gagnantes avant le stop : {len(done)}. "
                            f"Ferme ce qui reste ouvert.", "rotating_light,x", "urgent"))
            elif name == "close":
                if sg["statut"] == "succes":
                    out.append((f"Signal cloture {sym}",
                                f"{sym} {side_txt} du {sg['signal_time']} UTC cloture apres 24 h : SUCCES "
                                f"(au moins un TP atteint, stop non touche). "
                                f"Pips moyens : {moy:+.1f}. Ferme ce qui reste ouvert.", "white_check_mark", "default"))
                else:
                    out.append((f"Signal neutre {sym}",
                                f"{sym} {side_txt} du {sg['signal_time']} UTC cloture apres 48 h : NEUTRE "
                                f"(aucun TP, stop non touche). Pips moyens : {moy:+.1f}. "
                                f"Ferme la position si elle est encore ouverte.", "zzz", "default"))
            else:
                k = int(name[2]) - 1
                jr[name] += 1
                extra = " SUCCES : signal termine, ferme tout." if name == "tp3" else ""
                out.append((f"{name.upper()} {sym}", f"{name.upper()} atteint : {sym} {side_txt} du "
                            f"{sg['signal_time']} UTC (+{TPS[k]} pips).{extra}", "white_check_mark",
                            "high" if name == "tp3" else "default"))
        if "end_time" in sg:
            if sg["end_time"] == keys[-1]:
                just_closed = True
            p = sg["parts"]
            jr[sg["statut"]] += 1
            jr["pips"] += sum(p) / 3
            log_history([sym, "ACHAT" if sg["side"] == 1 else "VENTE", sg["signal_time"],
                         fmt(sym, sg["ref_price"]),
                         "oui" if p[0] > 0 else "non", "oui" if p[1] > 0 else "non", "oui" if p[2] > 0 else "non",
                         "oui" if sg["cloture"] == "stop" else "non", f"{sum(p) / 3:.1f}", sg["end_time"],
                         sg["statut"], sg["cloture"]])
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
    ensure_deadlines(sg)
    day_bucket(st, now)["signaux"] += 1
    txt = (f"{word} {sym} (compte DEMO)\n"
           f"Entree (prix repere) : {fmt(sym, ref)}\n"
           f"TP1 {fmt(sym, tps_px[0])} (+{TPS[0]}) | TP2 {fmt(sym, tps_px[1])} (+{TPS[1]}) | "
           f"TP3 {fmt(sym, tps_px[2])} (+{TPS[2]})\n"
           f"STOP {fmt(sym, sl_px)} (-{SL_PIPS})\n"
           f"A faire : 3 positions egales, regle les pips depuis TON prix d'ouverture.\n"
           f"Si ce signal a plus de 15 min ({max(delay, 0)} min de retard ici) ou si le prix a bouge de plus de "
           f"3 pips, mieux vaut passer.\n"
           f"Cloture automatique : TP3 = succes, stop = echec ; sinon bilan a 24 h (48 h si rien).")
    out.append((f"{word} {sym}", txt,
                "chart_with_upwards_trend" if side == 1 else "chart_with_downwards_trend", "high"))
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
        for title, text, tags, prio in process_pair(sym, keys, bars, st, now, topic):
            print(title + " : " + text.replace("\n", " | "))
            notify(topic, title, text, tags, prio)
            sent += 1
        if n < len(PAIRS) - 1:
            time.sleep(10)                 # limite gratuite : 8 requetes par minute (ici 6 par minute)
    sent += maybe_summaries(st, now, topic)
    save_state(st)
    print(f"Termine. {sent} message(s). {len(st['open'])} signal(aux) ouvert(s).")


if __name__ == "__main__":
    main()
