#!/usr/bin/env python3
"""RADAR TRADE - test sur l'historique (bougies 30 min, paires majeures).

Regles du test (celles de l'utilisateur) :
  - gain (TP)  = 20 pips
  - perte (SL) = 32 pips
  - spread     = 1 pip (compte Standard Exness, a verifier)
  - entree a l'ouverture de la bougie suivant le signal
  - si TP et SL sont touches dans la meme bougie : on compte la perte (prudent)
  - une seule position a la fois par paire et par regle
  - donnees coupees en 2 : 60 % "apprentissage", 40 % "test" (jamais vu)

Aucune dependance : bibliotheque standard Python uniquement.
La cle est lue dans la variable d'environnement TWELVE_DATA_KEY. Elle n'est jamais affichee.
"""
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request

PAIRS = ["EUR/USD", "GBP/USD", "USD/JPY", "USD/CHF", "AUD/USD", "USD/CAD", "NZD/USD"]
TP_PIPS = 20.0
SL_PIPS = 32.0
SPREAD_PIPS = 1.0
PAGES = int(os.environ.get("PAGES", "8"))       # 8 pages x 5000 bougies
PAUSE = float(os.environ.get("PAUSE", "8.5"))   # limite gratuite : 8 requetes / minute
BREAK_EVEN = SL_PIPS / (TP_PIPS + SL_PIPS)      # 61,5 %
FCFA_PER_PIP = 75.0                             # valeur indicative donnee par l'utilisateur


# ---------------------------------------------------------------- donnees
def fetch_pair(symbol, key):
    rows = {}
    end = None
    for page in range(PAGES):
        params = {"symbol": symbol, "interval": "30min", "outputsize": "5000",
                  "timezone": "UTC", "apikey": key}
        if end:
            params["end_date"] = end
        url = "https://api.twelvedata.com/time_series?" + urllib.parse.urlencode(params)
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                data = json.loads(r.read().decode())
        except Exception as e:  # noqa
            print(f"  {symbol}: erreur reseau ({type(e).__name__})")
            break
        if data.get("status") == "error" or "values" not in data:
            print(f"  {symbol}: arret page {page + 1} -> {data.get('message', 'reponse vide')[:120]}")
            break
        vals = data["values"]
        for v in vals:
            rows[v["datetime"]] = (float(v["open"]), float(v["high"]), float(v["low"]), float(v["close"]))
        oldest = min(v["datetime"] for v in vals)
        if len(vals) < 5000 or oldest == end:
            break
        end = oldest
        time.sleep(PAUSE)
    keys = sorted(rows)
    return keys, [rows[k] for k in keys]


def atr(h, l, c, n=14):
    out = [None] * len(c)
    tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
                          for i in range(1, len(c))]
    for i in range(n, len(c)):
        out[i] = sum(tr[i - n + 1:i + 1]) / n
    return out



# ----------------------------------------------------------- simulation
def simulate(bars, pip, sigs, start, end):
    """Retourne la liste de (indice_entree, gagnant?, nb_bougies)."""
    o, h, l = [b[0] for b in bars], [b[1] for b in bars], [b[2] for b in bars]
    s, tp, sl = SPREAD_PIPS * pip, TP_PIPS * pip, SL_PIPS * pip
    trades = []
    i = max(start, 1)
    n = len(bars)
    while i < min(end, n - 1):
        sig = sigs[i]
        if sig == 0:
            i += 1
            continue
        e = i + 1                                  # entree a l'ouverture suivante
        px = o[e]
        res = None
        for j in range(e, n):
            if sig == 1:
                hit_tp = h[j] >= px + s + tp
                hit_sl = l[j] <= px + s - sl
            else:
                hit_tp = l[j] <= px - s - tp
                hit_sl = h[j] >= px - s + sl
            if hit_sl:
                res = (False, j - e + 1, j)
                break
            if hit_tp:
                res = (True, j - e + 1, j)
                break
        if res is None:
            break                                  # trade non termine : on l'ignore
        trades.append((e, res[0], res[1]))
        i = res[2] + 1                             # une seule position a la fois
    return trades


def wilson_low(w, n, z=1.96):
    if n == 0:
        return 0.0
    p = w / n
    d = 1 + z * z / n
    centre = p + z * z / (2 * n)
    adj = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (centre - adj) / d


def summarize(trades):
    n = len(trades)
    w = sum(1 for t in trades if t[1])
    rate = w / n if n else 0.0
    exp_pips = rate * TP_PIPS - (1 - rate) * SL_PIPS if n else 0.0
    dur = sum(t[2] for t in trades) / n / 2.0 if n else 0.0   # en heures (2 bougies = 1 h)
    return n, w, rate, exp_pips, dur, wilson_low(w, n)


def wilson_low(w, n, z=1.96):
    if n == 0:
        return 0.0
    p = w / n
    d = 1 + z * z / n
    centre = p + z * z / (2 * n)
    adj = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (centre - adj) / d


def summarize(trades):
    n = len(trades)
    w = sum(1 for t in trades if t[1])
    rate = w / n if n else 0.0
    exp_pips = rate * TP_PIPS - (1 - rate) * SL_PIPS if n else 0.0
    dur = sum(t[2] for t in trades) / n / 2.0 if n else 0.0   # en heures (2 bougies = 1 h)
    return n, w, rate, exp_pips, dur, wilson_low(w, n)



# ------------------------------------------------------------ signaux
def pct_rank_atr(at, n=500):
    """Part des 500 dernieres bougies dont l'ATR est plus faible que l'ATR actuel."""
    out = [None] * len(at)
    for i in range(n + 20, len(at)):
        w = at[i - n:i]
        a = at[i]
        out[i] = sum(1 for x in w if x < a) / n
    return out


def wick_signals(bars, at, rank, kind, ratio, ctx, vol_min, hours):
    o = [b[0] for b in bars]
    h = [b[1] for b in bars]
    l = [b[2] for b in bars]
    c = [b[3] for b in bars]
    n = len(c)
    sig = [0] * n
    for i in range(max(ctx, 520), n):
        if rank[i] is None or rank[i] < vol_min:
            continue
        if not (WIN_START <= hours[i] < WIN_END):
            continue
        body = abs(c[i] - o[i])
        R = h[i] - l[i]
        if R <= 0:
            continue
        lw = min(o[i], c[i]) - l[i]
        uw = h[i] - max(o[i], c[i])
        low_ctx = l[i] <= min(l[i - ctx:i])
        high_ctx = h[i] >= max(h[i - ctx:i])
        if kind == "hammer":
            if body <= 0:
                continue
            if lw >= ratio * body and uw <= 0.5 * body and low_ctx:
                sig[i] = 1
            elif uw >= ratio * body and lw <= 0.5 * body and high_ctx:
                sig[i] = -1
        else:  # pin bar
            if lw >= ratio * R and low_ctx:
                sig[i] = 1
            elif uw >= ratio * R and high_ctx:
                sig[i] = -1
    return sig


WIN_START, WIN_END = 9, 22      # signaux seulement de 9h a 22h (heure UTC = heure du Burkina)

GRID = {
    "hammer": {"ratio": (1.5, 2.0, 3.0), "ctx": (5, 10, 20), "vol": (0.5, 0.6, 0.7)},
    "pin": {"ratio": (0.55, 0.66, 0.75), "ctx": (5, 10, 20), "vol": (0.5, 0.6, 0.7)},
}
BASE = {"hammer": (2.0, 10, 0.5), "pin": (0.66, 10, 0.5)}
LABEL = {"hammer": "Marteau / etoile filante", "pin": "Pin bar"}


def main():
    import datetime as dt
    from statistics import median
    key = os.environ.get("TWELVE_DATA_KEY", "").strip()
    if not key:
        print("Cle TWELVE_DATA_KEY absente.")
        sys.exit(1)
    print(f"Signaux uniquement entre {WIN_START}h et {WIN_END}h (UTC)")
    print(f"Seuil de rentabilite : {BREAK_EVEN * 100:.1f} % (TP {TP_PIPS:.0f} / SL {SL_PIPS:.0f} pips, spread {SPREAD_PIPS:.0f} pip)")
    F = 3
    grid_res = {}      # (kind, ratio, ctx, vol) -> [trades par pli]
    base_pair = {}     # (kind, pair) -> trades (tous plis)
    base_month = {}    # kind -> {mois: [gagnes, total]}
    base_roll = {}     # kind -> [trades traversant 22h UTC, total, gain_pips_total]
    for sym in PAIRS:
        keys, bars = fetch_pair(sym, key)
        if len(bars) < 3000:
            print(f"{sym}: {len(bars)} bougies, ignoree")
            continue
        print(f"{sym}: {len(bars)} bougies de {keys[0]} a {keys[-1]}")
        pip = 0.01 if "JPY" in sym else 0.0001
        h_, l_, c_ = [b[1] for b in bars], [b[2] for b in bars], [b[3] for b in bars]
        at = atr(h_, l_, c_)
        rank = pct_rank_atr(at)
        hours = [int(k[11:13]) for k in keys]
        ts = [dt.datetime.strptime(k, "%Y-%m-%d %H:%M:%S") for k in keys]
        dayid = [(t - dt.timedelta(hours=22)).toordinal() for t in ts]
        cuts = [int(len(bars) * k / F) for k in range(F + 1)]
        for kind, g in GRID.items():
            for ratio in g["ratio"]:
                for ctx in g["ctx"]:
                    for vol in g["vol"]:
                        sig = wick_signals(bars, at, rank, kind, ratio, ctx, vol, hours)
                        slot = grid_res.setdefault((kind, ratio, ctx, vol), [[] for _ in range(F)])
                        allt = []
                        for f in range(F):
                            tr = simulate(bars, pip, sig, cuts[f], cuts[f + 1])
                            slot[f] += tr
                            allt += tr
                        if (ratio, ctx, vol) == BASE[kind]:
                            base_pair.setdefault((kind, sym), []).extend(allt)
                            bm = base_month.setdefault(kind, {})
                            br = base_roll.setdefault(kind, [0, 0, 0.0])
                            for (e, win, nb) in allt:
                                m = keys[e][:7]
                                b = bm.setdefault(m, [0, 0])
                                b[0] += 1 if win else 0
                                b[1] += 1
                                ex = min(e + nb - 1, len(bars) - 1)
                                br[1] += 1
                                br[2] += TP_PIPS if win else -SL_PIPS
                                if dayid[ex] != dayid[e]:
                                    br[0] += 1
        time.sleep(PAUSE)

    print("\n=== 1. SOLIDITE : 27 reglages voisins par methode ===")
    print("(ratio mèche | fenêtre de creux | seuil de volatilité) -> gagnés par période / total / moy par trade")
    for kind in GRID:
        rows = []
        for (k, ratio, ctx, vol), parts in grid_res.items():
            if k != kind:
                continue
            ss = [summarize(p) for p in parts]
            tot = summarize([t for p in parts for t in p])
            rows.append(((ratio, ctx, vol), ss, tot))
        pos = sum(1 for r in rows if r[2][3] > 0)
        allpos = sum(1 for r in rows if all(x[3] > 0 for x in r[1]))
        med = median(r[2][2] for r in rows) * 100
        print(f"\n{LABEL[kind]} : {len(rows)} reglages. Positifs au total : {pos}. Positifs dans les 3 periodes : {allpos}. "
              f"Taux de gain median : {med:.1f} %")
        for (par, ss, tot) in sorted(rows, key=lambda r: -r[2][3])[:6]:
            print(f"  {par} -> {ss[0][2]*100:.1f}/{ss[1][2]*100:.1f}/{ss[2][2]*100:.1f} % | {tot[0]} trades | {tot[3]:+.2f}p ({tot[3]*FCFA_PER_PIP:+.0f}F)")
        for (par, ss, tot) in sorted(rows, key=lambda r: r[2][3])[:3]:
            print(f"  pire: {par} -> {tot[2]*100:.1f} % | {tot[0]} trades | {tot[3]:+.2f}p")

    print("\n=== 2. PAIRE PAR PAIRE (reglage de base) ===")
    for kind in GRID:
        print(f"\n{LABEL[kind]} {BASE[kind]}")
        for sym in PAIRS:
            t = base_pair.get((kind, sym))
            if t:
                s = summarize(t)
                print(f"  {sym}: {s[0]} trades | {s[2]*100:.1f} % | {s[3]:+.2f}p ({s[3]*FCFA_PER_PIP:+.0f}F)")

    print("\n=== 3. MOIS PAR MOIS (reglage de base, mois avec 15 trades minimum) ===")
    for kind in GRID:
        ms = [(m, v) for m, v in sorted(base_month[kind].items()) if v[1] >= 15]
        pos = sum(1 for m, v in ms if (v[0] / v[1]) * TP_PIPS - (1 - v[0] / v[1]) * SL_PIPS > 0)
        print(f"\n{LABEL[kind]} : {pos} mois positifs sur {len(ms)}")
        print("  " + " ".join(f"{m[2:]}:{v[0]/v[1]*100:.0f}%" for m, v in ms))

    print("\n=== 4. SWAP (frais de nuit) ===")
    for kind in GRID:
        cross, tot, pips = base_roll[kind]
        exp = pips / tot if tot else 0
        share = cross / tot if tot else 0
        print(f"{LABEL[kind]} : {share*100:.0f} % des trades passent la nuit (22h UTC). "
              f"Gain moyen avant swap : {exp:+.2f} pip ({exp*FCFA_PER_PIP:+.0f} F). "
              f"Frais de nuit maximum supportable par trade passant la nuit : "
              f"{(exp*FCFA_PER_PIP/share if share else 0):.0f} F")
    print("\nFin.")


if __name__ == "__main__":
    main()
