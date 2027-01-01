"""Трите скалпинг стратегии от видеото „Scalping Strategies Explained“ (TikTok @bandztrading0, 11:52 мин), записани като точни правила.

Сигналът е при затваряне на 5-минутна свещ, входът е на отварянето на следващата. Всичко се смята само от вече затворени свещи.

  fvg    Сетъп 1. 30 мин: посока по структурата (BOS/CHoCH) и FVG по посоката. 5 мин: цената се връща в празнината, взима
         ликвидност под предишно дъно (фитил под него, затваряне над него) и после затваря над последния връх (CHoCH).
         Стоп под фитила, цел: следващият връх на 30 мин.
  liq    Сетъп 2. 30 мин: неударен връх над цената, към който тя върви (ликвидност). 5 мин: взета ликвидност в обратната
         посока, вход веднага щом свещта затвори обратно. Стоп под фитила с повече въздух, цел: самият връх.
  eqh    Сетъп 3. 5 мин: тренд, два равни върха, пробив, връщане до нивото и свещ, затворила над върха на предишната.
         Стоп под дъното на отката, цел 2 пъти риска (толкова са кутиите във видеото).
  line   Сетъп 3 с по-точен вход: равните върхове са на 30 мин, входът е пробив на тренд линията на отката на 5 мин.
         Стоп под дъното, цел: върхът преди отката.

Продажбите се смятат като покупки върху огледална цена, за да са правилата напълно еднакви.
Числата в Q са от настройките, които се виждат във видеото (Swing Length 14, Wick-Body 0.5, EQH 0.2 ATR); където видеото не дава число,
е избрано преди теста и е отбелязано с „наше“.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

STEP, HTF = 300, 1800
NAMES = dict(fvg="Празнина + взета ликвидност", liq="Към ликвидността", eqh="Равни върхове, откат", line="Равни върхове, тренд линия")
Q = dict(k_htf=14,        # видеото: Swing Length 14
         k_dir=3,         # наше: къса структура за „накъде върви цената“ в сетъп 2
         k_ltf=5,         # наше: връх/дъно на 5 мин = 5 свещи от двете страни
         wick=0.5,        # видеото: Wick-Body Ratio 0.5
         eq=0.2,          # видеото: ATR Multiplier 0.2 за равни върхове
         fvg_min=0.25,    # наше: празнината е поне 1/4 ATR на 30 мин
         fvg_age=96,      # наше: до 2 дни назад
         sweep=96,        # наше: взетото дъно е до 8 часа назад
         confirm=24,      # наше: CHoCH до 2 часа след взетата ликвидност
         pad=0.1, pad_liq=0.5,   # наше: въздух зад фитила, в ATR(5 мин); сетъп 2: „не слагай стопа прекалено близо“
         min_rr=1.0,      # видеото: да има място до следващото ниво
         rr_eqh=2.0)      # от кутиите във видеото


def atr(h, l, c, n=14):
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    return pd.Series(tr).ewm(alpha=1 / n, adjust=False, min_periods=n).mean().values


def pivots(h, l, k):
    """Върхове и дъна с k свещи от двете страни. Известни са чак k свещи по-късно."""
    hh = pd.Series(h).rolling(2 * k + 1, center=True).max().values
    ll = pd.Series(l).rolling(2 * k + 1, center=True).min().values
    return np.flatnonzero((h == hh) & np.r_[True, h[1:] != h[:-1]]), np.flatnonzero((l == ll) & np.r_[True, l[1:] != l[:-1]])


def higher(t, o, h, l, c, tf=HTF):
    """Свещи от по-висок таймфрейм и за всяка 5-мин свещ: колко от тях вече са затворени."""
    b = t // tf
    s = np.flatnonzero(np.r_[True, b[1:] != b[:-1]])
    e = np.r_[s[1:], len(t)] - 1
    known = np.searchsorted((b[s] + 1) * tf, t + STEP, "right")
    return b[s] * tf, o[s], np.maximum.reduceat(h, s), np.minimum.reduceat(l, s), c[e], known


def structure(h, l, c, k):
    """Посоката след всяка свещ: 1 след затваряне над последния връх, -1 под последното дъно (BOS/CHoCH)."""
    PH, PL = pivots(h, l, k)
    isH, isL = np.zeros(len(c), bool), np.zeros(len(c), bool)
    isH[PH], isL[PL] = True, True
    d, out, sh, sl = 0, np.zeros(len(c), int), None, None
    for j in range(len(c)):
        if j >= k:
            if isH[j - k]:
                sh = h[j - k]
            if isL[j - k]:
                sl = l[j - k]
        if sh is not None and c[j] > sh:
            d, sh = 1, None
        elif sl is not None and c[j] < sl:
            d, sl = -1, None
        out[j] = d
    return out


def levels(h, l, k, keep=400):
    """Неударените върхове след всяка свещ (кортежи от цени, възходящо)."""
    PH, _ = pivots(h, l, k)
    isH = np.zeros(len(h), bool)
    isH[PH] = True
    cur, out = [], []
    for j in range(len(h)):
        changed = [x for x in cur if x[0] > h[j] and j - x[1] <= keep]
        if j >= k and isH[j - k] and h[j - k] >= h[j - k:j + 1].max():
            changed.append((h[j - k], j - k))
        cur = changed
        out.append(cur)
    return out


def gaps(h, l, c, a, trend, q):
    """Бичите празнини (дъно, връх), които след всяка свещ още важат: правени са в тренда нагоре и цената не е затворила под тях."""
    cur, out = [], []
    for j in range(len(c)):
        cur = [g for g in cur if c[j] >= g[0] and j - g[2] <= q["fvg_age"]] if trend[j] == 1 else []
        if j >= 2 and trend[j] == 1 and np.isfinite(a[j]) and l[j] - h[j - 2] >= q["fvg_min"] * a[j]:
            cur = cur + [(h[j - 2], l[j], j)]
        out.append(cur)
    return out


def equal_breaks(h, l, c, a, trend, k, q, wait=60):
    """Пробиви на равни върхове в тренд нагоре: [(свещ на пробива, ниво)]."""
    PH, _ = pivots(h, l, k)
    out = []
    for p1, p2 in zip(PH[:-1], PH[1:]):
        pairs = [(p1, p2)]
        for a1, a2 in pairs:
            i0 = a2 + k
            if i0 >= len(c) or not np.isfinite(a[i0]) or abs(h[a1] - h[a2]) > q["eq"] * a[i0] or a2 - a1 > 10 * k:
                continue
            lv = max(h[a1], h[a2])
            if (c[a1:i0 + 1] > lv).any():
                continue
            up = np.flatnonzero(c[i0 + 1:i0 + 1 + wait] > lv)
            if len(up) and trend[i0 + 1 + up[0] - 1] == 1:
                out.append((i0 + 1 + int(up[0]), float(lv)))
    return out


def signals(t, o, h, l, c, q=Q, only=None):
    """[(i, посока, сетъп, стоп, цел)], подредени по време. i е затворената 5-мин свещ, която дава сигнала."""
    out = []
    for side in (1, -1):
        x = (o, h, l, c) if side > 0 else (-o, -l, -h, -c)
        out += [(i, side, n, side * s, side * g) for i, n, s, g in _longs(t, *x, q, only or tuple(NAMES))]
    return sorted(out, key=lambda x: (x[0], x[2], x[1]))


def _longs(t, O, H, L, C, q, only):
    n, k, res = len(C), q["k_ltf"], []
    A = atr(H, L, C)
    _, bo, bh, bl, bc, known = higher(t, O, H, L, C)
    ba = atr(bh, bl, bc)
    trend, near = structure(bh, bl, bc, q["k_htf"]), structure(bh, bl, bc, q["k_dir"])
    zones, tops = gaps(bh, bl, bc, ba, trend, q), levels(bh, bl, q["k_htf"])
    PH, PL = pivots(H, L, k)

    def goal(price, j):
        up = [x[0] for x in tops[j] if x[0] > price]
        return min(up) if up else None

    def add(i, name, stop, g):
        if g is not None and C[i] > stop and g - C[i] >= q["min_rr"] * (C[i] - stop):
            res.append((i, name, float(stop), float(g)))

    # сетъпи 1 и 2: взета ликвидност на 5 мин
    if "fvg" in only or "liq" in only:
        wait = None
        for i in range(300, n):
            j = known[i] - 1
            if j < 60 or not np.isfinite(A[i]):
                continue
            if wait:
                i0, low, line = wait
                if L[i] < low or i - i0 > q["confirm"]:
                    wait = None
                elif C[i] > line:
                    wait = None
                    add(i, "fvg", low - q["pad"] * A[i], goal(C[i], j))
            lows = PL[np.searchsorted(PL, i - q["sweep"]):np.searchsorted(PL, i - k, "right")]
            if not len(lows):
                continue
            # дъно, което до тази свещ не е било взето, а сега е: фитил под него и затваряне над него
            hit = [p for p in lows if L[i] < L[p] < C[i] and L[p + 1:i].min() >= L[p]]
            body = max(abs(C[i] - O[i]), 1e-12)
            if not hit or (min(O[i], C[i]) - L[i]) / body < q["wick"]:
                continue
            if "liq" in only and near[j] == 1:
                add(i, "liq", L[i] - q["pad_liq"] * A[i], goal(C[i], j))
            if "fvg" in only and trend[j] == 1 and any(L[i] <= z[1] and C[i] >= z[0] for z in zones[j]):
                line = H[hit[-1]:i].max()
                if C[i] > line:
                    add(i, "fvg", L[i] - q["pad"] * A[i], goal(C[i], j))
                else:
                    wait = (i, L[i], line)

    # сетъп 3 на една рамка (5 мин)
    if "eqh" in only:
        for b, lv in equal_breaks(H, L, C, A, structure(H, L, C, k), k, q):
            touch = None
            for i in range(b + 1, min(b + 60, n)):
                if C[i] < lv - 0.5 * A[i]:
                    break
                if touch is None and L[i] <= lv + 0.1 * A[i]:
                    touch = i
                if touch is not None and C[i] > H[i - 1] and C[i] > lv:
                    stop = L[touch:i + 1].min() - q["pad"] * A[i]
                    res.append((i, "eqh", float(stop), float(C[i] + q["rr_eqh"] * (C[i] - stop))))
                    break

    # сетъп 3 с 30 мин за нивото и 5 мин за входа
    if "line" in only:
        ends = np.searchsorted(known, np.arange(1, len(bc) + 1))          # 5-мин свещта, с която се затваря всяка 30-мин
        for b, lv in equal_breaks(bh, bl, bc, ba, structure(bh, bl, bc, k), k, q):
            i0, touch = ends[b], None
            for i in range(i0 + 1, min(i0 + 48 * 6, n)):
                j = known[i] - 1
                if C[i] < lv - 0.5 * ba[j]:
                    break
                if touch is None and L[i] <= lv + 0.1 * ba[j]:
                    touch = i
                if touch is None:
                    continue
                top = i0 + int(np.argmax(H[i0:i]))
                if top >= touch:
                    break                                                 # нов връх след допира: откатът е свършил без вход
                ph = PH[np.searchsorted(PH, top + 1):np.searchsorted(PH, i - k, "right")]
                if not len(ph):
                    continue
                m = ((H[ph] - H[top]) / (ph - top)).max()                 # най-плоската линия: всички върхове са под нея
                if C[i] > H[top] + m * (i - top) and C[i] > lv:
                    add(i, "line", L[touch:i + 1].min() - q["pad"] * A[i], H[top])
                    break
    return res
