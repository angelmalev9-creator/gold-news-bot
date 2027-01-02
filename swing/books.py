"""Две стратегии за Nasdaq от свободно публикувани книжки, записани без промяна на правилата. Само за теста (books_test.py), ботът не търгува по тях.

  noise  Zarattini, Aziz, Barbon: „Beat the Market: An Effective Intraday Momentum Strategy for S&P500 ETF (SPY)“, Swiss Finance Institute 24-97.
         Зоната на шума за всеки час от деня е средното движение от отварянето до този час през последните 14 дни, около по-високото (по-ниското) от днешното
         отваряне и вчерашното затваряне. На всеки кръгъл и половин час: цената над зоната и над VWAP е покупка, под зоната и под VWAP е продажба.
         Излиза, щом на такава проверка цената се върне през границата или VWAP, или в 16:00 Ню Йорк. Без цел.
         Размер: сметката по min(4, 2% / обичайното дневно движение за последните 14 дни).
  orb    Zarattini, Aziz: „Can Day Trading Really Be Profitable?“, SSRN 4416622. Посоката на първата 5-минутна свещ, вход на отварянето на втората,
         стоп в другия ѝ край, цел 10 пъти риска, иначе изход в 16:00.

Всичко се смята от затворени свещи, входът е на отварянето на следващата.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

NY = "America/New_York"
OPEN, CLOSE, FULL = 9.5, 16.0, 60             # сесията; за историята се броят дните с поне 60 от 78 свещи
LOOK, EVERY, TARGET, MAX_LEV, ORB_TARGET = 14, 6, 0.02, 4.0, 10.0


class Book:
    def __init__(self, m, v=None):
        self.m, n = m, len(m.t)
        x = pd.to_datetime(m.t, unit="s", utc=True).tz_convert(NY)
        hour, day = x.hour.values + x.minute.values / 60, x.strftime("%Y%m%d").values
        ok = np.flatnonzero((hour >= OPEN) & (hour < CLOSE - 1e-9))
        v = np.full(n, np.nan) if v is None else np.where(v > 0, v, np.nan)
        self.up, self.dn, self.vwap, self.lev = (np.full(n, np.nan) for _ in range(4))
        self.check, self.last, self.first = np.zeros(n, bool), np.zeros(n, bool), np.zeros(n, bool)
        moves, rets, pc = [], [], None
        for s in np.split(ok, np.flatnonzero(day[ok][1:] != day[ok][:-1]) + 1) if len(ok) else ():
            slot = np.round((hour[s] - OPEN) * 12).astype(int)
            o0, c = m.o[s[0]], m.c[s]
            if slot[0] == 0:
                self.first[s[0]] = True
                if len(moves) >= LOOK and len(rets) >= LOOK:
                    with np.errstate(invalid="ignore"):
                        q = np.array(moves[-LOOK:])
                        sg = (np.nansum(q, axis=0) / np.maximum(np.isfinite(q).sum(0), 1))[slot]
                    self.up[s], self.dn[s] = max(o0, pc) * (1 + sg), min(o0, pc) * (1 - sg)
                    sd = np.std(rets[-LOOK:], ddof=1)
                    self.lev[s] = min(MAX_LEV, TARGET / sd) if sd > 0 else MAX_LEV
                    self.check[s] = (slot + 1) % EVERY == 0
            w = pd.Series(v[s]).ffill().values
            w = np.ones(len(s)) if np.isnan(w).any() else w
            self.vwap[s] = np.cumsum((m.h[s] + m.l[s] + c) / 3 * w) / np.cumsum(w)
            self.last[s] = slot >= 77
            if s[-1] + 1 < n and m.t[s[-1] + 1] - m.t[s[-1]] > 1800:
                self.last[s[-1]] = True                                   # скъсен ден
            if len(s) >= FULL:
                a = np.full(78, np.nan)
                a[slot] = abs(c / o0 - 1)
                moves.append(a)
                if pc:
                    rets.append(c[-1] / pc - 1)
                pc = c[-1]

    def level(self, k, side):
        """Следящият стоп на noise след свещ k."""
        return max(self.up[k], self.vwap[k]) if side > 0 else min(self.dn[k], self.vwap[k])

    def leave(self, j, side):
        """Изходът на noise, влязла на свещ j, или None, ако още тече."""
        m = self.m
        for k in range(j, len(m.t)):
            if self.last[k] or (k > j and m.t[k] - m.t[k - 1] > 1800):
                return dict(k=k, exit=float(m.c[k]), why="край на деня")
            if self.check[k] and side * (m.c[k] - self.level(k, side)) < 0:
                return dict(k=k, exit=float(m.o[k + 1]), why="върна се в зоната") if k + 1 < len(m.t) else None
        return None

    def signals(self):
        """[(i, посока, сетъп, разстояние до стопа, разстояние до целта или ливъридж)], по една позиция наведнъж за всеки сетъп."""
        m, out, busy = self.m, [], -1
        for i in np.flatnonzero(self.first[:-1]):
            d = m.c[i] - m.o[i]
            if d and m.t[i + 1] - m.t[i] == 300:
                side = 1 if d > 0 else -1
                r = side * (m.o[i + 1] - (m.l[i] if side > 0 else m.h[i]))
                if r > 0:
                    out.append((int(i), side, "orb", float(r), float(ORB_TARGET * r)))
        for i in np.flatnonzero(self.check[:-1] & ~self.last[:-1]):
            if i < busy or m.t[i + 1] - m.t[i] > 900:
                continue
            c = m.c[i]
            side = 1 if c > self.level(i, 1) else -1 if c < self.level(i, -1) else 0
            if side:
                out.append((int(i), side, "noise", float(abs(m.o[i + 1] - self.level(i, side))), float(self.lev[i])))
                x = self.leave(i + 1, side)
                busy = x["k"] if x else len(m.t)
        return sorted(out, key=lambda x: x[0])
