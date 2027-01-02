"""Стратегията на Carmine Rosato от видеото „I Traded LIVE With the BEST Scalper In The World“ (IQCapital, YouTube 1abHBAsntm0, 47:45 мин), записана като точни правила.

Той търгува S&P 500 фючърс ръчно, с графика на 1 минута, footprint и Bookmap. Всеки вход минава през три неща: среда, място, потвърждение (CLC).

  zone    Зона на търсене: рязък спад, свиване, рязко излизане нагоре. Покупка при ПЪРВОТО връщане до зоната, ако реакцията е веднага.
  fail    Фалшив пробив: нов връх на деня, който се проваля и цената затваря обратно под него (сделката на живо във видеото).
  trap    P-форма (за покупка: b-форма): силен натиск до важно ниво без резултат, свещта затваря в обратния си край. Хванатите затварят на загуба.
  thin    Тънка зона: след рязко движение цената се връща в празното място, през което е минала бързо, и бива отхвърлена.
  retest  Пробив на върха на деня и покупка чак при връщането до него, никога в самото движение.

  Среда: първите два часа след отварянето (9:30-11:30 Ню Йорк), защото после обемът и скоростта изчезват. Не купува в горната част на деня и не продава в
  долната („не се бъркай в средата“), освен при retest и thin, които вървят с движението.
  Риск: винаги една и съща сума, стопът е там, където идеята се проваля, целта е следващото място, което пазарът може да стигне, и е поне 2 пъти риска.
  Излиза само на стоп или цел; при +2R стопът отива на входа.

Какво липсва: безплатните свещи нямат реални сделки по цена, затова натискът се вижда по формата на свещта, не по делтата.
Всичко се смята само от затворени свещи; продажбите са същите правила върху огледална цена. Размерите са в ATR(14), за да важат за всяка цена.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .scalp import atr

NY = "America/New_York"
NAMES = dict(zone="Зона на търсене/предлагане", fail="Фалшив пробив", trap="Хванати купувачи/продавачи", thin="Връщане в тънката зона", retest="Пробив и връщане")
Q = dict(hours=(9.5, 11.5), pad=0.1, rr=2.0, max_rr=5.0,
         drop=3.0, base=(3, 8), base_h=2.0, rally=1.5, rally_bars=8, wait=36, deep=0.5,       # zone: спад, свиване, излизане, колко дълго се чака връщането, колко дълбоко може да влезе
         age=3, back=3,                                                                       # fail: върхът е поне на 15 мин; провалът е до 15 мин
         size=1.0, wick=0.5, close=0.3, near=0.25,                                            # trap: размер, опашка, къде затваря, колко близо до нивото
         body=1.2, thin_wait=24,                                                              # thin
         brk=0.5, ret_wait=12, tol=0.25)                                                      # retest


def prepare(t, o, h, l, c, step=300):
    """Това, което важи и за двете посоки: ATR, час, ден, връх/дъно от отварянето, вчерашни и нощни нива."""
    x = pd.to_datetime(t, unit="s", utc=True).tz_convert(NY)
    hour = x.hour.values + x.minute.values / 60
    day = x.strftime("%Y%m%d").values
    rth = (hour >= 9.5) & (hour < 16)
    a = atr(h, l, c)
    n = len(t)
    first = np.full(n, -1)                       # първата свещ след отварянето за същия ден
    st = np.flatnonzero(rth & np.r_[True, ~(rth[:-1] & (day[1:] == day[:-1]))])
    for k, s in enumerate(st):
        e = st[k + 1] if k + 1 < len(st) else n
        m = s + np.flatnonzero(rth[s:e])
        first[m] = s
    return dict(t=t, a=a, hour=hour, close_hour=hour + step / 3600, first=first, starts=st, step=step)


def outside(P, h, l):
    """Вчерашният връх и нощният връх за всеки ден (ключ: първата свещ на деня)."""
    out, prev = {}, None
    for s in P["starts"]:
        e = s + int((P["first"][s:s + 100000 if s + 100000 < len(h) else None] == s).sum())
        night = h[prev[1]:s] if prev and s - prev[1] < 20000 else np.empty(0)
        out[s] = [x for x in ((h[prev[0]:prev[1]].max() if prev else None), (night.max() if len(night) else None)) if x is not None]
        prev = (s, e)
    return out


def signals(t, o, h, l, c, q=None, only=None, step=300):
    """[(i, посока, сетъп, стоп, цел)], подредени по време. i е затворената свещ, която дава сигнала."""
    q, P, out = dict(Q, **(q or {})), prepare(t, o, h, l, c, step), []
    for side in (1, -1):
        x = (o, h, l, c) if side > 0 else (-o, -l, -h, -c)
        out += [(i, side, n, side * s, side * g) for i, n, s, g in _longs(P, *x, q, only or tuple(NAMES))]
    return sorted(out, key=lambda x: (x[0], x[2], x[1]))


def _longs(P, O, H, L, C, q, only):
    A, first, n, res = P["a"], P["first"], len(C), []
    x, y = q["hours"]
    ok = (P["close_hour"] > x) & (P["close_hour"] <= y) & (first >= 0) & np.isfinite(A)
    lows = {s: [-v for v in w] for s, w in outside(P, -L, -H).items()}            # вчерашно и нощно дъно
    TR = H - L

    def add(i, name, low, goals, rr=None):
        """low: мястото, под което идеята е грешна; goals: местата, които пазарът може да стигне, от близкото към далечното."""
        stop = low - q["pad"] * A[i]
        r = C[i] - stop
        if r <= 0:
            return
        for g in goals:
            if g - C[i] >= q["rr"] * r:
                res.append((i, name, float(stop), float(min(g, C[i] + q["max_rr"] * r))))
                return

    def place(i):
        """Къде е цената в диапазона на деня: 0 дъното, 1 върхът."""
        s = first[i]
        a, b = L[s:i + 1].min(), H[s:i + 1].max()
        return (C[i] - a) / max(b - a, 1e-12)

    def goals(i):
        s = first[i]
        return sorted({float(H[max(i - 12, 0):i + 1].max()), float(H[s:i + 1].max())})

    for i in np.flatnonzero(ok):
        s, a = int(first[i]), A[i]
        if i < 300:
            continue
        up = C[i] > O[i]

        if "fail" in only and up and i - s >= q["age"] + 1:
            b = max(i - q["back"] + 1, s + q["age"])
            low = L[b:i + 1].min()
            lv = [float(L[s:b].min())] if b - (s + int(np.argmin(L[s:b]))) >= q["age"] else []
            hit = [v for v in lv + lows[s] if low < v < C[i] and L[max(b - q["age"], s):b].min() >= v]
            # първото затваряне обратно над нивото, след като е било взето
            if hit and (C[i - 1] <= max(hit) or L[i] < max(hit)) and place(i) < 0.5:
                add(i, "fail", low, goals(i))

        if "trap" in only and i - s >= 1:
            for k in (1, 2):
                j = i - k + 1
                if j < s:
                    break
                lo, hi, op = L[j:i + 1].min(), H[j:i + 1].max(), O[j]
                R = hi - lo
                if R >= q["size"] * a * (1 if k == 1 else 1.3) and (min(op, C[i]) - lo) >= q["wick"] * R and hi - C[i] <= q["close"] * R:
                    lv = lows[s] + ([float(L[s:j].min())] if j > s else [])
                    if any(lo <= v + q["near"] * a and C[i] >= v - q["near"] * a for v in lv) and place(i) < 0.6:
                        add(i, "trap", lo, goals(i))
                        break

        if "thin" in only and up:
            for k in range(i - 2, max(i - q["thin_wait"], s), -1):
                lo, hi = H[k - 1], L[k + 1]                       # празното място нагоре
                if hi > lo and C[k] - O[k] >= q["body"] * A[k] and C[i] > lo:
                    seg = L[k + 2:i]
                    if (not len(seg) or seg.min() > hi) and L[i] <= hi and L[i] > lo - q["tol"] * a and C[i] >= (lo + hi) / 2:
                        add(i, "thin", min(L[i], lo), [float(H[k:i + 1].max()), float(C[i] + 3 * (C[i] - min(L[i], lo) + q["pad"] * a))])
                    break

        if "retest" in only and up and i - s >= q["age"] + 3:
            for k in range(i - 1, max(i - q["ret_wait"], s + q["age"]), -1):
                top = float(H[s:k].max())
                if C[k] > top + q["brk"] * a and C[k - 1] <= top and k - (s + int(np.argmax(H[s:k]))) >= q["age"]:
                    if L[i] <= top + q["tol"] * a and C[i] > top and (k + 1 == i or L[k + 1:i].min() > top + q["tol"] * a):
                        add(i, "retest", min(L[i], top), [float(C[i] + 3 * (C[i] - min(L[i], top) + q["pad"] * a))])
                    break

    if "zone" in only:
        res += _zones(P, O, H, L, C, A, ok, q, add, res)
    return res


def _zones(P, O, H, L, C, A, ok, q, add, res):
    """Спад, свиване, излизане нагоре; после първото връщане. Сделките ги добавя add."""
    n, used = len(C), set()
    a0, a1 = q["base"]
    for s in range(300, n - a0 - 2):
        a = A[s]
        if not a > 0 or H[s:s + a0].max() - L[s:s + a0].min() > q["base_h"] * a:
            continue
        m = a0
        while m < a1 and s + m < n and H[s:s + m + 1].max() - L[s:s + m + 1].min() <= q["base_h"] * a:
            m += 1
        lo, hi = L[s:s + m].min(), H[s:s + m].max()
        if H[max(s - 8, 0):s].max() - lo < q["drop"] * a or L[max(s - 8, 0):s].min() < lo:
            continue
        v = None
        for j in range(s + m, min(s + m + q["rally_bars"], n)):
            if L[j] < lo:
                break
            if C[j] >= hi + q["rally"] * a:
                v = j
                break
        if v is None:
            continue
        for i in range(v + 1, min(v + q["wait"], n)):
            if L[i] <= hi + 0.1 * a:                                  # първото докосване
                for k in (i, i + 1):                                  # реакцията е веднага: същата или следващата свещ
                    if k >= n or L[i:k + 1].min() < hi - q["deep"] * (hi - lo):
                        break
                    if C[k] > O[k] and C[k] > hi:
                        if ok[k] and (k, round(hi, 6)) not in used:
                            used.add((k, round(hi, 6)))
                            add(k, "zone", float(L[i:k + 1].min()), [float(H[v:k + 1].max())])
                        break
                break
    return []
