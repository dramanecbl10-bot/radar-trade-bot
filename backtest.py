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


# ---------------------------------------------------------- indicateurs
def ema(values, n):
    out, k, prev = [], 2.0 / (n + 1), None
    for v in values:
        prev = v if prev is None else v * k + prev * (1 - k)
        out.append(prev)
    return out


def rsi(closes, n=14):
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    out[n] = 100 - 100 / (1 + ag / al) if al else 100.0
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
        out[i] = 100 - 100 / (1 + ag / al) if al else 100.0
    return out


def bollinger(closes, n=20, k=2.0):
    up, lo = [None] * len(closes), [None] * len(closes)
    for i in range(n - 1, len(closes)):
        w = closes[i - n + 1:i + 1]
        m = sum(w) / n
        sd = math.sqrt(sum((x - m) ** 2 for x in w) / n)
        up[i], lo[i] = m + k * sd, m - k * sd
    return up, lo


# ------------------------------------------------------------- regles
# Chaque regle produit une liste : +1 (achat), -1 (vente) ou 0 pour chaque bougie,
# calculee uniquement avec les bougies deja fermees (aucune triche sur le futur).
def stochastic(h, l, c, n=14, ks=3, ds=3):
    raw = [None] * len(c)
    for i in range(n - 1, len(c)):
        hh, ll = max(h[i - n + 1:i + 1]), min(l[i - n + 1:i + 1])
        raw[i] = 50.0 if hh == ll else 100 * (c[i] - ll) / (hh - ll)

    def sma(v, k):
        out = [None] * len(v)
        for i in range(len(v)):
            w = v[max(0, i - k + 1):i + 1]
            if i - k + 1 >= 0 and all(x is not None for x in w):
                out[i] = sum(w) / k
        return out
    k = sma(raw, ks)
    return k, sma(k, ds)


def atr(h, l, c, n=14):
    out = [None] * len(c)
    tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
                          for i in range(1, len(c))]
    for i in range(n, len(c)):
        out[i] = sum(tr[i - n + 1:i + 1]) / n
    return out


def build_signals(bars, pip):
    from bisect import bisect_right
    o = [b[0] for b in bars]
    h = [b[1] for b in bars]
    l = [b[2] for b in bars]
    c = [b[3] for b in bars]
    n = len(c)
    r = rsi(c)
    bu, bl = bollinger(c)
    e9, e21, e50, e200 = ema(c, 9), ema(c, 21), ema(c, 50), ema(c, 200)
    e12, e26 = ema(c, 12), ema(c, 26)
    macd = [a - b for a, b in zip(e12, e26)]
    sig9 = ema(macd, 9)
    sk, sd = stochastic(h, l, c)
    at = atr(h, l, c)

    # pivots (creux / sommets), confirmes 3 bougies apres
    plow, phigh = [], []
    for j in range(3, n - 3):
        if l[j] == min(l[j - 3:j + 4]):
            plow.append(j)
        if h[j] == max(h[j - 3:j + 4]):
            phigh.append(j)

    def recent(piv, i, span):
        hi = bisect_right(piv, i - 3)
        lo = bisect_right(piv, i - span)
        return piv[lo:hi]

    def body(i):
        return abs(c[i] - o[i])

    def rng(i):
        return h[i] - l[i]

    def low_ctx(i, k=10):     # la bougie i est au plus bas des k dernieres : contexte de baisse
        return i >= k and l[i] <= min(l[i - k:i])

    def high_ctx(i, k=10):
        return i >= k and h[i] >= max(h[i - k:i])

    S = {}

    def put(name, fn, start=30):
        arr = [0] * n
        for i in range(start, n):
            try:
                arr[i] = fn(i)
            except (TypeError, ZeroDivisionError):
                arr[i] = 0
        S[name] = arr

    # ---------- bougies
    def hammer(i):
        if rng(i) <= 0 or body(i) <= 0:
            return 0
        lw, uw = min(o[i], c[i]) - l[i], h[i] - max(o[i], c[i])
        if lw >= 2 * body(i) and uw <= 0.5 * body(i) and low_ctx(i):
            return 1
        if uw >= 2 * body(i) and lw <= 0.5 * body(i) and high_ctx(i):
            return -1
        return 0
    put("Marteau / Etoile filante", hammer)

    def pin(i):
        R = rng(i)
        if R <= 0:
            return 0
        lw, uw = min(o[i], c[i]) - l[i], h[i] - max(o[i], c[i])
        if lw >= 0.66 * R and low_ctx(i):
            return 1
        if uw >= 0.66 * R and high_ctx(i):
            return -1
        return 0
    put("Pin bar (longue meche)", pin)

    def doji(i):
        if rng(i) <= 0 or body(i) > 0.1 * rng(i):
            return 0
        if r[i] < 30:
            return 1
        if r[i] > 70:
            return -1
        return 0
    put("Doji en zone extreme", doji)

    def engulf(i):
        pb, cb = c[i - 1] - o[i - 1], c[i] - o[i]
        if pb < 0 < cb and o[i] <= c[i - 1] and c[i] >= o[i - 1] and low_ctx(i - 1, 8):
            return 1
        if pb > 0 > cb and o[i] >= c[i - 1] and c[i] <= o[i - 1] and high_ctx(i - 1, 8):
            return -1
        return 0
    put("Avalement", engulf)

    def piercing(i):
        pb, cb = c[i - 1] - o[i - 1], c[i] - o[i]
        mid = (o[i - 1] + c[i - 1]) / 2
        if pb < 0 < cb and o[i] <= c[i - 1] and mid < c[i] < o[i - 1] and low_ctx(i - 1, 8):
            return 1
        if pb > 0 > cb and o[i] >= c[i - 1] and o[i - 1] < c[i] < mid and high_ctx(i - 1, 8):
            return -1
        return 0
    put("Perce-nuage / Voile noir", piercing)

    def harami(i):
        pb, cb = c[i - 1] - o[i - 1], c[i] - o[i]
        if pb < 0 < cb and body(i - 1) > 0 and o[i] >= c[i - 1] and c[i] <= o[i - 1] and low_ctx(i - 1, 8):
            return 1
        if pb > 0 > cb and body(i - 1) > 0 and o[i] <= c[i - 1] and c[i] >= o[i - 1] and high_ctx(i - 1, 8):
            return -1
        return 0
    put("Harami", harami)

    def star(i):
        b2 = body(i - 2)
        if rng(i - 2) <= 0 or b2 < 0.6 * rng(i - 2):
            return 0
        small = body(i - 1) < 0.3 * b2
        if small and c[i - 2] < o[i - 2] and c[i] > o[i] and c[i] > (o[i - 2] + c[i - 2]) / 2 and low_ctx(i - 1, 8):
            return 1
        if small and c[i - 2] > o[i - 2] and c[i] < o[i] and c[i] < (o[i - 2] + c[i - 2]) / 2 and high_ctx(i - 1, 8):
            return -1
        return 0
    put("Etoile du matin / du soir", star)

    def soldiers(i):
        up = all(c[k] > o[k] and c[k] > c[k - 1] for k in (i - 2, i - 1, i))
        dn = all(c[k] < o[k] and c[k] < c[k - 1] for k in (i - 2, i - 1, i))
        if up and low_ctx(i - 2, 8):
            return 1
        if dn and high_ctx(i - 2, 8):
            return -1
        return 0
    put("3 soldats / 3 corbeaux", soldiers)

    def tweezer(i):
        tol = 0.1 * at[i]
        if c[i - 1] < o[i - 1] and c[i] > o[i] and abs(l[i] - l[i - 1]) <= tol and low_ctx(i - 1, 8):
            return 1
        if c[i - 1] > o[i - 1] and c[i] < o[i] and abs(h[i] - h[i - 1]) <= tol and high_ctx(i - 1, 8):
            return -1
        return 0
    put("Pince (tweezer)", tweezer)

    # ---------- supports / resistances
    def sr_bounce(i):
        tol = 0.4 * at[i]
        for j in recent(plow, i, 200)[-6:]:
            if i - j > 6 and abs(l[i] - l[j]) <= tol and c[i] > o[i] and c[i] > l[j]:
                return 1
        for j in recent(phigh, i, 200)[-6:]:
            if i - j > 6 and abs(h[i] - h[j]) <= tol and c[i] < o[i] and c[i] < h[j]:
                return -1
        return 0
    put("Rebond support / resistance", sr_bounce, 60)

    def sr_break(i):
        tol = 0.2 * at[i]
        hs = recent(phigh, i, 150)[-4:]
        ls = recent(plow, i, 150)[-4:]
        for j in hs:
            if c[i - 1] <= h[j] and c[i] > h[j] + tol and i - j > 6:
                return 1
        for j in ls:
            if c[i - 1] >= l[j] and c[i] < l[j] - tol and i - j > 6:
                return -1
        return 0
    put("Cassure support / resistance", sr_break, 60)

    def donchian(i):
        if c[i] > max(h[i - 20:i]):
            return 1
        if c[i] < min(l[i - 20:i]):
            return -1
        return 0
    put("Cassure des 20 bougies", donchian)

    def fibo(i):
        w = 60
        hh = max(h[i - w:i])
        ll = min(l[i - w:i])
        ih = h.index(hh, i - w)
        il = l.index(ll, i - w)
        R = hh - ll
        if R < 3 * at[i]:
            return 0
        if il < ih:   # hausse puis repli
            lvl = hh - 0.618 * R
            if abs(l[i] - lvl) <= 0.1 * R and c[i] > o[i] and i - ih > 3:
                return 1
        else:         # baisse puis rebond
            lvl = ll + 0.618 * R
            if abs(h[i] - lvl) <= 0.1 * R and c[i] < o[i] and i - il > 3:
                return -1
        return 0
    put("Fibonacci 61,8 %", fibo, 80)

    # ---------- figures
    def double(i):
        tol = 4 * pip if pip < 0.001 else 4 * pip
        lows = recent(plow, i, 60)
        if len(lows) >= 2:
            a, b = lows[-2], lows[-1]
            if b - a >= 5 and abs(l[a] - l[b]) <= tol and i - b <= 12:
                neck = max(h[a:b + 1])
                if c[i] > neck >= c[i - 1]:
                    return 1
        highs = recent(phigh, i, 60)
        if len(highs) >= 2:
            a, b = highs[-2], highs[-1]
            if b - a >= 5 and abs(h[a] - h[b]) <= tol and i - b <= 12:
                neck = min(l[a:b + 1])
                if c[i] < neck <= c[i - 1]:
                    return -1
        return 0
    put("Double creux W / double sommet M", double, 60)

    def hns(i):
        hs = recent(phigh, i, 90)
        if len(hs) >= 3:
            a, b, d = hs[-3:]
            if h[b] > h[a] and h[b] > h[d] and abs(h[a] - h[d]) <= 0.3 * (h[b] - min(l[a:d + 1])):
                neck = min(min(l[a:b + 1]), min(l[b:d + 1]))
                if c[i] < neck <= c[i - 1] and i - d <= 12:
                    return -1
        ls = recent(plow, i, 90)
        if len(ls) >= 3:
            a, b, d = ls[-3:]
            if l[b] < l[a] and l[b] < l[d] and abs(l[a] - l[d]) <= 0.3 * (max(h[a:d + 1]) - l[b]):
                neck = max(max(h[a:b + 1]), max(h[b:d + 1]))
                if c[i] > neck >= c[i - 1] and i - d <= 12:
                    return 1
        return 0
    put("Epaule-tete-epaule (et inverse)", hns, 100)

    # ---------- indicateurs
    def rsi_x(i):
        if r[i - 1] >= 30 > r[i]:
            return 1
        if r[i - 1] <= 70 < r[i]:
            return -1
        return 0
    put("RSI 30/70", rsi_x)

    def boll(i):
        if c[i] < bl[i] and r[i] < 35:
            return 1
        if c[i] > bu[i] and r[i] > 65:
            return -1
        return 0
    put("Bollinger + RSI", boll)

    def macd_x(i):
        if macd[i - 1] <= sig9[i - 1] and macd[i] > sig9[i] and macd[i] < 0:
            return 1
        if macd[i - 1] >= sig9[i - 1] and macd[i] < sig9[i] and macd[i] > 0:
            return -1
        return 0
    put("MACD croisement", macd_x, 40)

    def stoch(i):
        if sk[i - 1] <= sd[i - 1] and sk[i] > sd[i] and sk[i] < 20:
            return 1
        if sk[i - 1] >= sd[i - 1] and sk[i] < sd[i] and sk[i] > 80:
            return -1
        return 0
    put("Stochastique 20/80", stoch, 40)

    def ema_x(i):
        if e9[i - 1] <= e21[i - 1] and e9[i] > e21[i]:
            return 1
        if e9[i - 1] >= e21[i - 1] and e9[i] < e21[i]:
            return -1
        return 0
    put("Croisement moyennes 9/21", ema_x)

    def trend(i):
        if e50[i] > e200[i] and r[i] < 40:
            return 1
        if e50[i] < e200[i] and r[i] > 60:
            return -1
        return 0
    put("Tendance + creux (50/200)", trend, 200)

    # ---------- confluence : plusieurs signaux d'accord (fenetre de 3 bougies)
    names = list(S.keys())
    for k in (2, 3):
        arr = [0] * n
        for i in range(30, n):
            up = dn = 0
            for nm in names:
                w = S[nm][i - 2:i + 1]
                if 1 in w and -1 not in w:
                    up += 1
                elif -1 in w and 1 not in w:
                    dn += 1
            if up >= k and dn == 0:
                arr[i] = 1
            elif dn >= k and up == 0:
                arr[i] = -1
        S[f"CONFLUENCE : {k} signaux ou plus"] = arr
    return S, (o, h, l, c), {"e50": e50, "e200": e200, "at": at}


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


def fmt_row(name, s):
    n, w, rate, exp_pips, dur, wl = s
    if n == 0:
        return f"{name:<40} {'0':>5}"
    return (f"{name:<40} {n:>5} {rate * 100:>6.1f}% {wl * 100:>6.1f}% "
            f"{exp_pips:>+7.2f}p {exp_pips * FCFA_PER_PIP:>+7.0f}F {dur:>6.1f}h")


HEADER = f"{'':<40} {'trades':>5} {'gagnes':>7} {'borne*':>7} {'moy/trade':>9} {'':>8} {'duree':>7}"


def variants_of(sig, hours, ex):
    """Meme signal, filtre de differentes facons. Retourne {nom_variante: liste}."""
    n = len(sig)
    e50, e200, at = ex["e50"], ex["e200"], ex["at"]
    # volatilite : ATR au-dessus ou au-dessous de la mediane des 500 dernieres bougies
    hi_vol = [False] * n
    for i in range(520, n):
        w = sorted(x for x in at[i - 500:i] if x is not None)
        if w and at[i] is not None:
            hi_vol[i] = at[i] > w[len(w) // 2]

    def f(cond):
        return [s if (s != 0 and cond(i, s)) else 0 for i, s in enumerate(sig)]
    return {
        "base": sig,
        "avec la tendance": f(lambda i, s: (s == 1 and e50[i] > e200[i]) or (s == -1 and e50[i] < e200[i])),
        "contre la tendance": f(lambda i, s: (s == 1 and e50[i] < e200[i]) or (s == -1 and e50[i] > e200[i])),
        "Londres+NY (7h-16h UTC)": f(lambda i, s: 7 <= hours[i] < 16),
        "Asie (0h-7h UTC)": f(lambda i, s: 0 <= hours[i] < 7),
        "forte volatilite": f(lambda i, s: hi_vol[i]),
        "faible volatilite": f(lambda i, s: not hi_vol[i] and i > 520),
    }


def main():
    import random
    key = os.environ.get("TWELVE_DATA_KEY", "").strip()
    if not key:
        print("Cle TWELVE_DATA_KEY absente.")
        sys.exit(1)
    print(f"Seuil de rentabilite : {BREAK_EVEN * 100:.1f} % (TP {TP_PIPS:.0f} / SL {SL_PIPS:.0f} pips, spread {SPREAD_PIPS:.0f} pip)")
    FOLDS = 3
    pool = {}      # (regle, variante) -> [trades_pli1, trades_pli2, trades_pli3]
    rnd = {}
    random.seed(7)
    for sym in PAIRS:
        keys, bars = fetch_pair(sym, key)
        if len(bars) < 3000:
            print(f"{sym}: {len(bars)} bougies, trop peu, ignoree")
            continue
        print(f"{sym}: {len(bars)} bougies de {keys[0]} a {keys[-1]}")
        pip = 0.01 if "JPY" in sym else 0.0001
        hours = [int(k[11:13]) for k in keys]
        sigs, _, ex = build_signals(bars, pip)
        rand_sig = [random.choice((-1, 1)) if random.random() < 0.02 else 0 for _ in bars]
        sigs["HASARD (entrees au hasard)"] = rand_sig
        cuts = [int(len(bars) * k / FOLDS) for k in range(FOLDS + 1)]
        for name, sig in sigs.items():
            vs = variants_of(sig, hours, ex) if not name.startswith("HASARD") else {"base": sig}
            for vname, vs_sig in vs.items():
                slot = pool.setdefault((name, vname), [[] for _ in range(FOLDS)])
                for f in range(FOLDS):
                    slot[f] += simulate(bars, pip, vs_sig, cuts[f], cuts[f + 1])
        time.sleep(PAUSE)

    base = pool.get(("HASARD (entrees au hasard)", "base"))
    if base:
        allt = [t for p in base for t in p]
        s = summarize(allt)
        print(f"\nREFERENCE (entrees au hasard) : {s[0]} trades, {s[2] * 100:.1f} % gagnes -> "
              "c'est ce que donne le pur hasard avec ce gain et cette perte.")

    rows = []
    for (name, vname), parts in pool.items():
        if name.startswith("HASARD"):
            continue
        ss = [summarize(p) for p in parts]
        if min(x[0] for x in ss) < 150:
            continue
        allt = [t for p in parts for t in p]
        tot = summarize(allt)
        rows.append((min(x[2] for x in ss), name, vname, ss, tot))
    print(f"\n{len(rows)} combinaisons avec au moins 150 trades dans chacune des 3 periodes.")
    ok = [r for r in rows if r[0] > BREAK_EVEN and r[4][5] > BREAK_EVEN]
    print(f"Combinaisons au-dessus de {BREAK_EVEN * 100:.1f} % dans les 3 periodes ET borne basse totale au-dessus du seuil : {len(ok)}")
    print("(par pur hasard on en attendrait environ 1 a 3 sur ce nombre)")
    print("\n=== 25 MEILLEURES (triees par leur pire periode) ===")
    print("regle | variante | gagnes par periode (1/2/3) | total | borne | moy/trade")
    for wmin, name, vname, ss, tot in sorted(rows, key=lambda r: -r[0])[:25]:
        print(f"{name} | {vname} | {ss[0][2] * 100:.1f}/{ss[1][2] * 100:.1f}/{ss[2][2] * 100:.1f} % | "
              f"{tot[0]} trades | {tot[5] * 100:.1f} % | {tot[3]:+.2f}p ({tot[3] * FCFA_PER_PIP:+.0f}F)")
    print("\nFin.")


if __name__ == "__main__":
    main()
