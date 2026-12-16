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

MAJORS = ["EUR/USD", "GBP/USD", "USD/JPY", "USD/CHF", "AUD/USD", "USD/CAD", "NZD/USD"]
CROSSES = ["EUR/JPY", "GBP/JPY", "EUR/GBP", "AUD/JPY", "CAD/JPY", "CHF/JPY", "EUR/CHF", "EUR/AUD"]
PAIRS = MAJORS
CROSS_SPREAD = 1.5   # hypothese prudente : spread plus large sur les croisees (a verifier sur Exness)
TP_PIPS = 20.0
SL_PIPS = 32.0
SPREAD_PIPS = 1.0
PAGES = int(os.environ.get("PAGES", "6"))       # 8 pages x 5000 bougies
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
def simulate(bars, pip, sigs, start, end, spread=None):
    """Retourne la liste de (indice_entree, gagnant?, nb_bougies)."""
    o, h, l = [b[0] for b in bars], [b[1] for b in bars], [b[2] for b in bars]
    s, tp, sl = (SPREAD_PIPS if spread is None else spread) * pip, TP_PIPS * pip, SL_PIPS * pip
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

WIN_START, WIN_END = 9, 22
SETTINGS = {"strict (2.0, 10, 0.5)": (2.0, 10, 0.5), "un peu plus large (2.0, 10, 0.3)": (2.0, 10, 0.3)}
TP_SETS = [(5, 10, 15), (8, 16, 24), (10, 20, 30), (15, 30, 45), (20, 40, 60), (10, 20, 40)]
SLS = [10, 15, 20, 30, 40, 60]
MODES = [("stop fixe", "fixed"), ("stop a l'entree apres l'objectif 1", "be"), ("stop suiveur (trailing)", "trail")]
MAXBARS = 1500


def run_scheme(bars, pip, sig, start, end, spread, tps, sl, mode):
    o = [b[0] for b in bars]
    h = [b[1] for b in bars]
    l = [b[2] for b in bars]
    s = spread * pip
    trades = []
    i = max(start, 1)
    n = len(bars)
    while i < min(end, n - 1):
        side = sig[i]
        if side == 0:
            i += 1
            continue
        e = i + 1
        px = o[e]
        parts = [None, None, None]
        tph = [False, False, False]
        stop = float(sl)
        end_idx = None
        tp1_done = False
        mfe = 0.0
        for j in range(e, min(n, e + MAXBARS)):
            eff = stop - mfe if mode == "trail" else stop      # perte (en pips) si le stop est touche
            if side == 1:
                stop_hit = l[j] <= px + s - eff * pip
            else:
                stop_hit = h[j] >= px - s + eff * pip
            if stop_hit:
                for k in range(3):
                    if parts[k] is None:
                        parts[k] = -eff
                end_idx = j
                break
            for k in range(3):
                if parts[k] is None:
                    if side == 1:
                        hit = h[j] >= px + s + tps[k] * pip
                    else:
                        hit = l[j] <= px - s - tps[k] * pip
                    if hit:
                        parts[k] = float(tps[k])
                        tph[k] = True
                        if k == 0:
                            tp1_done = True
            if all(p is not None for p in parts):
                end_idx = j
                break
            if mode == "be" and tp1_done:
                stop = 0.0
            if mode == "trail":
                if side == 1:
                    mfe = max(mfe, (h[j] - (px + s)) / pip)
                else:
                    mfe = max(mfe, ((px - s) - l[j]) / pip)
        if end_idx is None:
            break
        trades.append((e, sum(parts) / 3.0, tuple(tph), parts[0] <= 0 and parts[2] <= 0 and parts[1] <= 0 and all(p < 0 for p in parts), end_idx))
        i = end_idx + 1
    return trades


def main():
    key = os.environ.get("TWELVE_DATA_KEY", "").strip()
    if not key:
        print("Cle TWELVE_DATA_KEY absente.")
        sys.exit(1)
    print(f"Test des niveaux de sortie : marteau, majeures, {WIN_START}h-{WIN_END}h UTC, spread {SPREAD_PIPS:.0f} pip. "
          "Le gain est reparti en 3 parts egales (objectifs 1, 2 et 3).")
    F = 3
    store = {}
    for sym in PAIRS:
        keys, bars = fetch_pair(sym, key)
        if len(bars) < 3000:
            print(f"{sym}: {len(bars)} bougies, ignoree")
            continue
        print(f"{sym}: {len(bars)} bougies de {keys[0]} a {keys[-1]}")
        pip = 0.01 if "JPY" in sym else 0.0001
        at = atr([x[1] for x in bars], [x[2] for x in bars], [x[3] for x in bars])
        rank = pct_rank_atr(at)
        hours = [int(k[11:13]) for k in keys]
        cuts = [int(len(bars) * k / F) for k in range(F + 1)]
        for sname, (ratio, ctx, vol) in SETTINGS.items():
            sig = wick_signals(bars, at, rank, "hammer", ratio, ctx, vol, hours)
            for tps in TP_SETS:
                for sl in SLS:
                    for mname, mode in MODES:
                        slot = store.setdefault((sname, tps, sl, mname), [[] for _ in range(F)])
                        for f in range(F):
                            for t in run_scheme(bars, pip, sig, cuts[f], cuts[f + 1], SPREAD_PIPS, tps, sl, mode):
                                slot[f].append((keys[t[0]][:10], t[1], t[2], t[3]))
        time.sleep(PAUSE)

    for sname in SETTINGS:
        print(f"\n=== REGLAGE {sname} ===")
        print("objectifs | perte | gestion | trades | gain moyen par signal (periodes 1/2/3) | objectif1 / 2 / 3 atteints | perte totale | jours gagnants")
        rows = []
        for (sn, tps, sl, mname), parts in store.items():
            if sn != sname:
                continue
            allt = [t for p in parts for t in p]
            if not allt:
                continue
            n = len(allt)
            avg = [sum(t[1] for t in p) / len(p) if p else 0 for p in parts]
            tot = sum(t[1] for t in allt) / n
            hit = [sum(1 for t in allt if t[2][k]) / n for k in range(3)]
            full_loss = sum(1 for t in allt if t[3]) / n
            byday = {}
            for t in allt:
                byday[t[0]] = byday.get(t[0], 0) + t[1]
            win_days = sum(1 for v in byday.values() if v > 0) / len(byday)
            ok = all(a > 0 for a in avg)
            rows.append((tot, ok, tps, sl, mname, n, avg, hit, full_loss, win_days))
        nok = sum(1 for r in rows if r[1])
        print(f"{len(rows)} combinaisons, dont {nok} positives dans les 3 periodes (marquees OK). Les 15 meilleures :")
        for (tot, ok, tps, sl, mname, n, avg, hit, fl, wd) in sorted(rows, key=lambda r: -r[0])[:15]:
            print(f"{'OK' if ok else '  '} {tps} | -{sl} | {mname} | {n} | {tot:+.2f}p ({avg[0]:+.2f}/{avg[1]:+.2f}/{avg[2]:+.2f}) | "
                  f"{hit[0]*100:.0f}/{hit[1]*100:.0f}/{hit[2]*100:.0f} % | {fl*100:.0f} % | {wd*100:.0f} %")
    print("\nOK = gain moyen positif dans les 3 periodes. Fin.")


if __name__ == "__main__":
    main()
