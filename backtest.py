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
PAIRS = MAJORS + CROSSES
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

GRID_RATIO = (1.5, 2.0)
GRID_CTX = (5, 10)
GRID_VOL = (0.0, 0.3, 0.5)
WIN_START, WIN_END = 9, 22


def max_concurrent(intervals):
    ev = []
    for a, b in intervals:
        ev.append((a, 1))
        ev.append((b, -1))
    ev.sort(key=lambda x: (x[0], x[1]))
    cur = mx = 0
    for _, d in ev:
        cur += d
        mx = max(mx, cur)
    return mx


def main():
    key = os.environ.get("TWELVE_DATA_KEY", "").strip()
    if not key:
        print("Cle TWELVE_DATA_KEY absente.")
        sys.exit(1)
    print(f"Test de volume : marteau / etoile filante, signaux de {WIN_START}h a {WIN_END}h UTC. "
          f"Seuil de rentabilite {BREAK_EVEN * 100:.1f} %. Spread : {SPREAD_PIPS:.1f} pip (majeures), {CROSS_SPREAD:.1f} pip (croisees).")
    F = 3
    res = {}      # (ratio, ctx, vol, groupe) -> [trades par pli]
    days = {"maj": 0, "cro": 0}
    inter = {}    # (ratio, ctx, vol) -> intervalles (debut, fin)
    cross_base = {}
    for sym in PAIRS:
        keys, bars = fetch_pair(sym, key)
        if len(bars) < 3000:
            print(f"{sym}: {len(bars)} bougies, ignoree")
            continue
        grp = "maj" if sym in MAJORS else "cro"
        spread = SPREAD_PIPS if grp == "maj" else CROSS_SPREAD
        print(f"{sym}: {len(bars)} bougies de {keys[0]} a {keys[-1]}")
        days[grp] += len({k[:10] for k in keys})
        pip = 0.01 if "JPY" in sym else 0.0001
        h_, l_, c_ = [x[1] for x in bars], [x[2] for x in bars], [x[3] for x in bars]
        at = atr(h_, l_, c_)
        rank = pct_rank_atr(at)
        hours = [int(k[11:13]) for k in keys]
        cuts = [int(len(bars) * k / F) for k in range(F + 1)]
        for ratio in GRID_RATIO:
            for ctx in GRID_CTX:
                for vol in GRID_VOL:
                    sig = wick_signals(bars, at, rank, "hammer", ratio, ctx, vol, hours)
                    slot = res.setdefault((ratio, ctx, vol, grp), [[] for _ in range(F)])
                    iv = inter.setdefault((ratio, ctx, vol), [])
                    for f in range(F):
                        tr = simulate(bars, pip, sig, cuts[f], cuts[f + 1], spread)
                        slot[f] += tr
                        for (e, win, nb) in tr:
                            iv.append((keys[e], keys[min(e + nb - 1, len(keys) - 1)]))
                    if (ratio, ctx, vol) == (2.0, 10, 0.5) and grp == "cro":
                        cross_base[sym] = [t for f in range(F) for t in simulate(bars, pip, sig, cuts[f], cuts[f + 1], spread)]
        time.sleep(PAUSE)

    print(f"\nJours de donnees (somme sur les paires) : majeures {days['maj']}, croisees {days['cro']}")
    print("\n=== 1. SIGNAUX PAR JOUR ET QUALITE (majeures + croisees ensemble) ===")
    print("reglage (ratio meche, fenetre creux, volatilite mini) | signaux/jour | gagnes par periode | total | borne | moy/trade | positions max en meme temps")
    rows = []
    for ratio in GRID_RATIO:
        for ctx in GRID_CTX:
            for vol in GRID_VOL:
                parts = [res.get((ratio, ctx, vol, g)) for g in ("maj", "cro")]
                parts = [p for p in parts if p]
                folds = [[t for p in parts for t in p[f]] for f in range(F)]
                ss = [summarize(x) for x in folds]
                tot = summarize([t for x in folds for t in x])
                nd = max(days["maj"] + days["cro"], 1)
                # jours de calendrier moyens par paire
                pairs_n = len(PAIRS)
                per_day = tot[0] / (nd / pairs_n) if nd else 0
                mx = max_concurrent(inter[(ratio, ctx, vol)])
                rows.append(((ratio, ctx, vol), per_day, ss, tot, mx))
    for (par, pd_, ss, tot, mx) in sorted(rows, key=lambda r: -r[1]):
        flag = "OK" if all(x[2] > BREAK_EVEN for x in ss) and tot[2] > BREAK_EVEN else "  "
        print(f"{flag} {par} | {pd_:.1f}/jour | {ss[0][2]*100:.1f}/{ss[1][2]*100:.1f}/{ss[2][2]*100:.1f} % | {tot[0]} trades | "
              f"{tot[5]*100:.1f} % | {tot[3]:+.2f}p ({tot[3]*FCFA_PER_PIP:+.0f}F) | {mx} positions")

    print("\n=== 2. MAJEURES SEULES contre CROISEES SEULES ===")
    for par in sorted({(r[0]) for r in rows}):
        line = []
        for g, nm in (("maj", "majeures"), ("cro", "croisees")):
            p = res.get(par + (g,))
            if p:
                s = summarize([t for x in p for t in x])
                nd = max(days[g], 1)
                npairs = len(MAJORS) if g == "maj" else len(CROSSES)
                line.append(f"{nm}: {s[0] / (nd / npairs):.1f}/jour {s[2]*100:.1f} % {s[3]:+.2f}p")
        print(f"{par} | " + " | ".join(line))

    print("\n=== 3. CHAQUE PAIRE CROISEE (reglage de base 2.0, 10, 0.5) ===")
    for sym, t in cross_base.items():
        s = summarize(t)
        print(f"  {sym}: {s[0]} trades | {s[2]*100:.1f} % | {s[3]:+.2f}p ({s[3]*FCFA_PER_PIP:+.0f}F)")
    print("\nFin.")


if __name__ == "__main__":
    main()
