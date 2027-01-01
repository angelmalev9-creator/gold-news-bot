"""Техниките от урок 4 на „Пътят към успеха“ (видео 55gKZiGLifA), записани като точни правила.

Сигналът е при затваряне на свещта, входът е на отварянето на следващата.
  1. Канал: две успоредни линии през 2 върха и 2 дъна. Сделка само по посока на канала, при отскок от линията.
  2. Поглъщане (само телата на свещите) при силно ниво: предишен връх/дъно.
  3. Двоен връх / двойно дъно при силно ниво. Вход: затваряне през ключовата линия.
  4. Същото с агресивен вход: затваряне през тренд линията от последния връх/дъно преди модела до ключовата точка.
„Винаги гледай наляво“: стопът е отвъд силното ниво, целта е малко преди предишния връх/дъно.

Урокът не дава числа за „сходно ниво“, „малко над“ и „силно ниво“. Тук те са в части от ATR(14) и са
избрани преди теста и сверени само с един пример на автора (виж tests.test_lesson).

Резултат (lesson_test.py, 2016-2026, 8 пазара, до 4 сесии): никоя техника не печели след разходите и без
разходи не е надеждно по-добра от случаен вход. Най-близо до нулата е двойният връх/дъно на 4 часа
(216 сделки, -0.01 R). Суинг ботът не търгува по тях. Двойният връх/дъно върви в отделна демо сметка: lesson_bot.py.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

Q = dict(piv=5, look=120, zone=0.5, pad=0.05, tol=0.25, twin=0.5, depth=1.5, trend=3.0, min_rr=1.0, max_bars_pat=60, chan=150)


def atr(h, l, c, n=14):
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    return pd.Series(tr).ewm(alpha=1 / n, adjust=False, min_periods=n).mean().values


def pivots(h, l, k):
    """Върхове и дъна: най-високата/най-ниската свещ сред k отляво и k отдясно. Известни са чак k свещи по-късно."""
    n = len(h)
    hh = pd.Series(h).rolling(2 * k + 1, center=True).max().values
    ll = pd.Series(l).rolling(2 * k + 1, center=True).min().values
    return np.flatnonzero((h == hh) & np.r_[True, h[1:] != h[:-1]]), np.flatnonzero((l == ll) & np.r_[True, l[1:] != l[:-1]])


def signals(o, h, l, c, q=Q):
    """Връща списък (i, посока, техника, стоп, цел). i е свещта, чието затваряне дава сигнала.
    Продажбите се смятат като покупки върху огледална цена, за да са правилата напълно еднакви."""
    out = []
    for side in (1, -1):
        if side > 0:
            O, H, L, C = o, h, l, c
        else:
            O, H, L, C = -o, -l, -h, -c
        out += [(i, side, name, side * s, None if t is None else side * t) for i, name, s, t in _longs(O, H, L, C, q)]
    return sorted(out, key=lambda x: x[0])


def _twins(i, a, H, L, PL, ph, pl, q):
    """Двойните дъна, които се виждат при свещ i: (дъно 1, дъно 2, ключова точка, връх преди модела, ключова линия, най-ниско)."""
    k = q["piv"]
    for p1, p2 in [(pl[-j], pl[-m]) for m in (1, 2) for j in range(m + 1, min(m + 4, len(pl) + 1))]:
        if not 2 * k <= p2 - p1 <= q["max_bars_pat"] or abs(L[p1] - L[p2]) > q["twin"] * a:
            continue
        m = p1 + 1 + int(np.argmax(H[p1 + 1:p2]))
        neck, bot = H[m], min(L[p1], L[p2])
        if neck - bot < q["depth"] * a or L[p1:i + 1].min() < bot:
            continue
        before = ph[ph < p1]
        if not len(before) or H[before[-1]] - bot < q["trend"] * a:      # преди модела цената трябва да е падала
            continue
        left = PL[(PL < p1 - 2 * k) & (PL >= p1 - 3 * q["look"])]
        if not len(left) or abs(L[left] - bot).min() > q["zone"] * a * 1.5:   # и да съвпада със силно ниво отляво
            continue
        yield p1, p2, m, before[-1], neck, bot


def forming(o, h, l, c, q=Q):
    """Двойни върхове и дъна, които в последната затворена свещ още чакат затваряне през ключовата линия:
    [(посока, точка 1, точка 2, ключова линия, стоп)]. Само за показване, вход има чак при пробива."""
    out, n, k = [], len(c), q["piv"]
    if n < 200:
        return out
    for side in (1, -1):
        H, L, C = (h, l, c) if side > 0 else (-l, -h, -c)
        i, a = n - 1, atr(H, L, C)[-1]
        PH, PL = pivots(H, L, k)
        ph, pl = (X[(X >= i - q["look"]) & (X <= i - k)] for X in (PH, PL))
        if not np.isfinite(a) or a <= 0 or len(ph) < 2 or len(pl) < 2:
            continue
        for p1, p2, m, _, neck, bot in _twins(i, a, H, L, PL, ph, pl, q):
            if i - p2 < q["max_bars_pat"] and not (C[p2:] > neck).any():
                out.append((side, int(p1), int(p2), float(side * neck), float(side * (bot - q["pad"] * a))))
                break
    return out


def _longs(O, H, L, C, q):
    n, k = len(C), q["piv"]
    A = atr(H, L, C)
    PH, PL = pivots(H, L, k)
    res = []
    used_dd, used_ag = set(), set()
    for i in range(200, n - 1):
        a = A[i]
        if not np.isfinite(a) or a <= 0:
            continue
        # познати към момента върхове и дъна
        ph = PH[max(0, np.searchsorted(PH, i - q["look"])):np.searchsorted(PH, i - k, "right")]
        pl = PL[max(0, np.searchsorted(PL, i - q["look"])):np.searchsorted(PL, i - k, "right")]
        if len(ph) < 2 or len(pl) < 2:
            continue

        def target(stop):
            """Най-близкият предишен връх, който дава поне 1:1, минус малък запас („преди силното ниво“)."""
            hs = H[ph] - q["pad"] * a
            hs = hs[hs - C[i] >= q["min_rr"] * (C[i] - stop)]
            return hs.min() if len(hs) else None

        # 2. бичо поглъщане в зона на подкрепа
        if C[i] > O[i] and C[i - 1] < O[i - 1] and O[i] <= C[i - 1] + 0.05 * a and C[i] >= O[i - 1] and C[i] - O[i] > 0.3 * a:
            low = min(L[i], L[i - 1])
            lv = L[pl]
            near = lv[(low <= lv + q["zone"] * a) & (C[i] > lv) & (low >= lv - q["zone"] * a)]
            fell = H[i - 10:i].max() - low >= 1.5 * a
            if len(near) and fell:
                st = min(low, near.min()) - q["pad"] * a
                res.append((i, "поглъщане", st, target(st)))

        # 3-4. двойно дъно
        for p1, p2, m, z, neck, bot in _twins(i, a, H, L, PL, ph, pl, q):
            stop, key = bot - q["pad"] * a, (p1, p2)
            if key not in used_dd and C[i] > neck and C[i - 1] <= neck and i - p2 <= q["max_bars_pat"]:
                used_dd.add(key)
                res.append((i, "двоен връх/дъно", stop, target(stop)))
            if key not in used_ag and key not in used_dd and m > z and H[z] > H[m]:
                line = lambda x: H[z] + (H[m] - H[z]) * (x - z) / (m - z)
                if C[i] > line(i) and C[i] < neck and i - p2 <= q["max_bars_pat"]:
                    used_ag.add(key)
                    res.append((i, "двоен връх/дъно, агресивен", stop, target(stop)))

        # 1. възходящ канал: две по-високи дъна, два по-високи върха, успоредни линии, отскок от долната.
        # Допирът може да е в някоя от последните 3 свещи, входът е при първата зелена, затворила над линията.
        done = False
        for l1, l2 in ((pl[-2], pl[-1]),) + (((pl[-3], pl[-1]), (pl[-3], pl[-2])) if len(pl) > 2 else ()):
            for h1, h2 in ((ph[-2], ph[-1]),) + (((ph[-3], ph[-1]), (ph[-3], ph[-2])) if len(ph) > 2 else ()):
                if done or L[l2] <= L[l1] + 0.5 * a or H[h2] <= H[h1] + 0.5 * a or i - min(l1, h1) > q["chan"] or max(l1, h1) > min(l2, h2):
                    continue
                sl, sh = (L[l2] - L[l1]) / (l2 - l1), (H[h2] - H[h1]) / (h2 - h1)
                if not 0.6 <= sl / sh <= 1 / 0.6:
                    continue
                line = lambda x: L[l2] + sl * (x - l2)
                lo, width = line(i), H[h2] - line(h2)
                x = np.arange(l2 + 1, i + 1)
                if width < 2 * a or i - l2 <= k or (C[x] < line(x) - q["tol"] * a).any():
                    continue
                t3 = np.arange(i - 2, i + 1)
                if (L[t3] <= line(t3) + 0.3 * a).any() and C[i] > lo and C[i] > O[i] and not C[i - 1] > max(O[i - 1], line(i - 1) + 0.3 * a):
                    st = min(lo, L[t3].min()) - q["pad"] * a
                    tp = H[h2] - q["pad"] * a                                  # последният връх, както в примерите с канал
                    res.append((i, "канал", st, tp if tp - C[i] >= q["min_rr"] * (C[i] - st) else None))
                    done = True
    return res
