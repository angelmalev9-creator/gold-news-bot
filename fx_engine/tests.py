#!/usr/bin/env python3
"""Автоматични тестове на симулатора (без мрежа, без LLM):  python -m fx_engine.tests  [-v]

Какво проверяват (виж TECH_AUDIT.md):
  1. Времеви индекси: H4/D1 по търговски сесии, без неделни стъбла, недовършената свещ не се ползва,
     решението на свещта се знае едва при затварянето ѝ.
  2. Изпълнение и разходи: ръчно сметнати сделки (ask/bid, EXTRA, суап), гап през стопа, къс стоп по ask.
  3. Без поглед в бъдещето и "решение на живо = бектест" за всеки модул.
  4. Вярност към методологиите: правилата на всеки модул, преизчислени НЕЗАВИСИМО (отделен, прост код),
     трябва да дават същите сигнали.
  5. Независим бектест на дневна трендова система - трябва да съвпада с двигателя.
  6. Контроли: двигателят трябва да ОТКРИВА заложено предимство и да НЕ допуска чист шум.
Тестове с реални данни се пропускат, ако data/fx липсва. FX_TEST_FRESH=1 проверява и свежестта на данните.
"""
import os
import sys
import unittest
import warnings

import numpy as np
import pandas as pd

from . import backtest as bt
from . import config as C
from . import data as D
from . import fusion as F
from . import regime as R
from . import skeptic as S
from . import streams as ST
from .indicators import atr
from .modules import MODULES

warnings.filterwarnings("ignore")
REAL = len(D.available()) >= 4
_CACHE = {}


def real_h1(sym, n=None):
    if sym not in _CACHE:
        _CACHE[sym] = D.load_h1(sym)
    x = _CACHE[sym]
    return x.iloc[-n:] if n else x


def synth_h1(days=420, seed=0, start="2021-01-04", drift=None, vol_d=0.006, p0=1.1, spread=0.00008):
    """Синтетичен H1 пазар с реалния график на форекса (сесии 17:00 Ню Йорк, без събота/неделя)."""
    idx = pd.date_range(start, periods=days * 24, freq="h", tz="UTC")
    idx = idx[D.session_day(idx).dayofweek < 5]
    rng = np.random.default_rng(seed)
    n = len(idx)
    r = rng.normal(0, vol_d / np.sqrt(24), n)
    if drift is not None:
        r = r + drift(n, rng)
    c = p0 * np.exp(np.cumsum(r))
    o = np.r_[p0, c[:-1]]
    w = np.abs(rng.normal(0, vol_d / np.sqrt(24) / 2, n))
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) + w, "low": np.minimum(o, c) - w, "close": c,
                         "spread": spread, "volume": rng.integers(50, 150, n).astype(float)}, index=idx)


def ctx_for(sym, tf, other=None, macro=None, cot=None, cal=None):
    return {"sym": sym, "tf": tf, "macro": macro or {}, "cot": cot or {}, "calendar": cal or [], "other": other or {}}


class FlatSwap:
    """Временно: плосък суап (за ръчните сметки)."""
    def __init__(self, rate=0.0):
        self.rate = rate

    def __enter__(self):
        self.old = (C.SWAP_MODEL, C.FINANCING_PA)
        C.SWAP_MODEL, C.FINANCING_PA = "flat", self.rate

    def __exit__(self, *a):
        C.SWAP_MODEL, C.FINANCING_PA = self.old


# ======================================================================= 1. Времеви индекси
class TestTimeIndex(unittest.TestCase):
    def test_d1_sessions_have_no_weekend_stubs(self):
        h1 = real_h1("EURUSD") if REAL else synth_h1()
        d1 = D.resample(h1, "D1")
        self.assertTrue(set(d1.index.dayofweek) <= {0, 1, 2, 3, 4}, "има дневни свещи в събота/неделя")
        per_year = len(d1) / ((d1.index[-1] - d1.index[0]).days / 365.25)
        self.assertTrue(250 <= per_year <= 265, f"{per_year:.0f} дневни свещи на година (очаква се ~260)")
        cnt = h1.groupby(D.session_day(h1.index)).size()
        self.assertGreaterEqual(cnt.median(), 22)

    def test_sunday_evening_belongs_to_monday(self):
        idx = pd.DatetimeIndex(["2024-01-07 22:00", "2024-01-07 23:00", "2024-01-08 10:00", "2024-07-07 21:00"], tz="UTC")
        sd = D.session_day(idx)
        self.assertEqual([str(x.date()) for x in sd], ["2024-01-08", "2024-01-08", "2024-01-08", "2024-07-08"])

    def test_incomplete_last_bar_is_dropped(self):
        h1 = synth_h1(days=30)
        full = D.resample(h1, "D1")
        cut = h1[h1.index <= full["t_last"].iloc[-3] - pd.Timedelta("5h")]     # средата на сесия
        part = D.resample(cut, "D1")
        self.assertLess(part.index[-1], full.index[-3])
        self.assertTrue((part["t_last"] <= cut.index[-1]).all())
        h4 = D.resample(cut, "H4")
        self.assertTrue(((h4["t_last"] - h4.index) == pd.Timedelta("3h")).iloc[-1], "последната H4 свещ е недовършена")

    def test_tf_decision_known_only_at_close(self):
        h1 = synth_h1(days=40)
        d1 = D.resample(h1, "D1")
        sig = pd.Series(np.arange(1, len(d1) + 1, dtype=float), index=d1.index)
        m = np.asarray(D.to_h1(sig, "D1", h1.index, d1["t_last"].values), dtype=float)
        for k in (5, 10, 20):
            tl = pd.Timestamp(d1["t_last"].iloc[k])
            self.assertEqual(m[h1.index.get_loc(tl)], sig.iloc[k])
            self.assertEqual(m[h1.index.get_loc(tl) - 1], sig.iloc[k - 1], "решението се вижда преди края на свещта")

    def test_daily_pnl_uses_sessions(self):
        h1 = synth_h1(days=365)
        d = bt.daily(h1.index, np.ones(len(h1)))
        self.assertTrue(set(d.index.dayofweek) <= {0, 1, 2, 3, 4})
        self.assertTrue(255 <= len(d) <= 265, len(d))


# ======================================================================= 2. Изпълнение и разходи
def _flat_market(n=60, p0=1.0, step=0.001, spread=0.0001):
    idx = pd.date_range("2024-01-08 00:00", periods=n, freq="h", tz="UTC")
    o = p0 + step * np.arange(n)
    return pd.DataFrame({"open": o, "high": o + 0.0005, "low": o - 0.0005, "close": o + step, "spread": spread,
                         "volume": 100.0}, index=idx)


class TestExecution(unittest.TestCase):
    def _run(self, h1, tgt, sym="EURUSD", **kw):
        vol = np.full(len(h1), C.TARGET_VOL)          # размер = 1
        return bt.run(h1, tgt, sym, vol=vol, **kw)

    # Двигателят сумира часовите доходности при постоянна експозиция (стандарт в изследванията);
    # затова тук стъпката е малка - сложната лихва е < 1e-8 и сравняваме точно разходите на входа/изхода.
    def test_long_round_trip_matches_real_fills(self):
        h1 = _flat_market(step=0.00001)
        tgt = np.zeros(len(h1))
        tgt[5:15] = 1                                  # решено при затварянето на 5..14 -> в позиция на 6..15
        with FlatSwap(0.0):
            r = self._run(h1, tgt)
        o, sp, ex = h1.open.values, h1.spread.values, C.EXTRA["EURUSD"]
        real = (o[16] - ex) / (o[6] + sp[6] + ex) - 1    # купува на ask + EXTRA, продава на bid - EXTRA
        self.assertAlmostEqual(r["pnl"].sum(), real, delta=1e-6)
        self.assertEqual(np.flatnonzero(r["pos"]).tolist(), list(range(6, 16)))

    def test_short_round_trip_matches_real_fills(self):
        h1 = _flat_market(step=-0.00001)
        tgt = np.zeros(len(h1))
        tgt[5:15] = -1
        with FlatSwap(0.0):
            r = self._run(h1, tgt)
        o, sp, ex = h1.open.values, h1.spread.values, C.EXTRA["EURUSD"]
        real = (o[6] - ex) / (o[16] + sp[16] + ex) - 1   # продава на bid, купува обратно на ask
        self.assertAlmostEqual(r["pnl"].sum(), real, delta=1e-6)

    def test_financing_flat_and_rates(self):
        h1 = _flat_market(step=0.0)
        tgt = np.zeros(len(h1))
        tgt[5:15] = 1
        with FlatSwap(0.02):
            r = self._run(h1, tgt, cost_mult=0.0)
        self.assertAlmostEqual(-r["pnl"].sum(), 0.02 * 10 / bt.HOURS_PA, places=9)

    def test_zero_costs_equal_gross(self):
        h1 = _flat_market()
        tgt = np.sign(np.sin(np.arange(len(h1)) / 4))
        with FlatSwap(0.0):
            r = self._run(h1, tgt, cost_mult=0.0)
        self.assertTrue(np.allclose(r["pnl"], r["gross"]))

    def test_stop_gap_fills_at_open_not_at_stop(self):
        h1 = _flat_market(step=0.0)
        h1.iloc[8, h1.columns.get_loc("open")] = 0.990      # гап надолу под стопа 0.995
        h1.iloc[8, h1.columns.get_loc("low")] = 0.989
        e = np.full(len(h1), np.nan); e[3] = 1
        st = np.full(len(h1), np.nan); st[3] = 0.995
        tg = np.full(len(h1), np.nan)
        pos, xpx, new, tail = ST.trade_sim(h1, e, st, tg, 0, None, None)
        self.assertEqual(xpx[8], 0.990)
        self.assertEqual(pos[4:9].tolist(), [1, 1, 1, 1, 1])
        self.assertEqual(pos[9], 0)

    def test_short_stop_triggers_on_ask(self):
        h1 = _flat_market(step=0.0, spread=0.0004)
        h1.iloc[7, h1.columns.get_loc("high")] = 1.0018      # bid high под стопа, но ask high = 1.0022 >= 1.0020
        e = np.full(len(h1), np.nan); e[3] = -1
        st = np.full(len(h1), np.nan); st[3] = 1.0020
        pos, xpx, new, tail = ST.trade_sim(h1, e, st, np.full(len(h1), np.nan), 0, None, None)
        self.assertAlmostEqual(xpx[7], 1.0020 - 0.0004)       # в bid термини; +спредът в разходите = точно стопа

    def test_open_trade_at_data_end_is_the_live_decision(self):
        h1 = _flat_market(step=0.0)
        e = np.full(len(h1), np.nan); e[len(h1) - 10] = 1
        pos, xpx, new, tail = ST.trade_sim(h1, e, np.full(len(h1), np.nan), np.full(len(h1), np.nan), 0, None, None)
        self.assertEqual(tail, 1.0)
        e2 = np.full(len(h1), np.nan); e2[-1] = -1                 # сигнал на последния бар
        self.assertEqual(ST.trade_sim(h1, e2, np.full(len(h1), np.nan), np.full(len(h1), np.nan), 0, None, None)[3], -1.0)

    @unittest.skipUnless(REAL, "няма данни")
    def test_swap_follows_rate_differential(self):
        idx = pd.DatetimeIndex(["2024-06-03"], tz="UTC")
        lj, sj = bt.swap_pa("USDJPY", idx)        # USD 5.5% срещу JPY ~0%: дълга USD/JPY получава
        self.assertLess(lj[0], 0)
        self.assertGreater(sj[0], 0)
        lx, sx = bt.swap_pa("XAUUSD", idx)        # злато: дълга позиция плаща долара + надценка
        self.assertGreater(lx[0], 0.04)


# ======================================================================= 3. Поглед в бъдещето и paper = бектест
@unittest.skipUnless(REAL, "няма данни")
class TestNoLookAheadAndLiveParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        syms = ["EURUSD", "GBPUSD", "XAUUSD", "XAGUSD", "AUDUSD", "USDCAD", "USDJPY", "NAS100"]
        cls.h1 = {s: real_h1(s, 16000) for s in syms if s in D.available()}
        cls.macro, cls.cot, cls.cal = D.load_macro(), D.load_cot(), D.load_calendar()

    def test_no_lookahead_every_module(self):
        bad = []
        for m, (fn, fam, tfs, grid) in MODULES.items():
            for tf in tfs:
                tfd = {s: D.resample(h, tf) for s, h in self.h1.items()}
                cx = ctx_for("EURUSD", tf, {o: v for o, v in tfd.items() if o != "EURUSD"}, self.macro, self.cot, self.cal)
                r = S.lookahead_check(fn, tfd["EURUSD"], cx, grid[0], cuts=4)
                if not r["ok"]:
                    bad.append((m, tf, r))
        self.assertEqual(bad, [])

    def test_live_decision_equals_backtest_every_module(self):
        bad = []
        for m, (fn, fam, tfs, grid) in MODULES.items():
            for tf in tfs:
                r = S.live_parity(fn, grid[0], self.h1, "EURUSD", tf, self.macro, self.cot, self.cal, cuts=4, window=8000)
                if r["mismatch"] > 1:          # 1 се допуска: гап през стопа на входа не се знае предварително
                    bad.append((m, tf, r))
        self.assertEqual(bad, [])

    def test_regime_live_equals_backtest(self):
        h = self.h1["EURUSD"]
        g = R.classify(h)
        for c in (12000, 14000, 15999):
            self.assertEqual(R.classify(h.iloc[c - 9000:c])[-1], g[c - 1])


# ======================================================================= 4. Вярност към методологиите
def _ema(x, n):
    a, out, e = 2 / (n + 1), np.full(len(x), np.nan), np.nan
    for i, v in enumerate(x):
        e = v if np.isnan(e) else a * v + (1 - a) * e
        out[i] = e if i >= n - 1 else np.nan
    return out


def _rsi_wilder(c, n):
    d = np.diff(c, prepend=np.nan)
    up, dn, out = np.nan, np.nan, np.full(len(c), np.nan)
    for i in range(1, len(c)):
        u, w = max(d[i], 0), max(-d[i], 0)
        up = u if np.isnan(up) else up + (u - up) / n
        dn = w if np.isnan(dn) else dn + (w - dn) / n
        if i >= n:
            out[i] = 100 - 100 / (1 + up / dn) if dn > 0 else np.nan
    return out


def _machine(li, si, lo, so):
    p, out = 0.0, np.zeros(len(li))
    for i in range(len(li)):
        if (p > 0 and lo[i]) or (p < 0 and so[i]):
            p = 0.0
        if li[i]:
            p = 1.0
        elif si[i]:
            p = -1.0
        out[i] = p
    return out


class TestMethodology(unittest.TestCase):
    """Всяко правило е написано наново с прост цикъл по описанието на метода и сравнено с модула."""

    @classmethod
    def setUpClass(cls):
        cls.h1 = real_h1("EURUSD", 30000) if REAL else synth_h1(days=1500, seed=3)
        cls.d1 = D.resample(cls.h1, "D1")
        cls.h4 = D.resample(cls.h1, "H4")

    def test_turtle_breakout_rules(self):
        df = self.d1
        out = MODULES["breakout"][0](df, ctx_for("EURUSD", "D1"), n=20, x=10)
        h, l, c = df.high.values, df.low.values, df.close.values
        N = atr(df, 20).values
        for i in range(25, len(df)):
            hi20, lo20 = h[i - 20:i].max(), l[i - 20:i].min()
            want = 1 if c[i] > hi20 else -1 if c[i] < lo20 else 0
            if want and not np.isnan(N[i]):
                self.assertEqual(out["entry"][i], want, i)
                self.assertAlmostEqual(out["stop"][i], c[i] - 2 * N[i] * want, places=9)
            elif not want:
                self.assertEqual(out["entry"][i], 0, i)
            self.assertEqual(bool(out["exit_long"][i]), bool(c[i] < l[i - 10:i].min()))
            self.assertEqual(bool(out["exit_short"][i]), bool(c[i] > h[i - 10:i].max()))

    def test_tsmom_monthly_sign_of_12m_return(self):
        df = self.d1
        pos = MODULES["momentum"][0](df, ctx_for("EURUSD", "D1"), lb=252)
        c = df.close.values
        cur, months = 0.0, 0
        for i in range(len(df)):
            nxt = df.index[i] + pd.offsets.BDay(1)
            if nxt.month != df.index[i].month:                # последният работен ден на месеца
                cur = float(np.sign(np.log(c[i] / c[i - 252]))) if i >= 252 else 0.0
                months += 1
            self.assertEqual(pos[i], cur, i)
        self.assertGreater(months, 10)

    def test_connors_rsi2_rules(self):
        df = self.h4
        pos = MODULES["mean_reversion"][0](df, ctx_for("EURUSD", "H4"), kind="rsi2", lvl=10)
        c = df.close.values
        r2 = _rsi_wilder(c, 2)
        s200 = pd.Series(c).rolling(200).mean().values
        s5 = pd.Series(c).rolling(5).mean().values
        want = _machine((r2 < 10) & (c > s200), (r2 > 90) & (c < s200), c > s5, c < s5)
        self.assertGreater((want != 0).mean(), 0.02)
        self.assertGreater((pos == want).mean(), 0.999)

    def test_bollinger_rules(self):
        df = self.h4
        pos = MODULES["mean_reversion"][0](df, ctx_for("EURUSD", "H4"), kind="bb", z=2.0)
        c = pd.Series(df.close.values)
        z = ((c - c.rolling(20).mean()) / c.rolling(20).std()).values
        want = _machine(z < -2, z > 2, z > 0, z < 0)
        self.assertGreater((pos == want).mean(), 0.999)

    def test_ema_cross_trend_rules(self):
        df = self.d1
        pos = MODULES["trend"][0](df, ctx_for("EURUSD", "D1"), fast=20, slow=50, adx_min=20)
        c = df.close.values
        f, s = _ema(c, 20), _ema(c, 50)
        from .indicators import adx
        a = adx(df, 14).values
        want = _machine((f > s) & (a > 20), (f < s) & (a > 20), f < s, f > s)
        self.assertGreater((pos == want).mean(), 0.999)

    def test_pin_bar_and_engulfing_definitions(self):
        df = self.h4
        o, h, l, c = df.open.values, df.high.values, df.low.values, df.close.values
        e50 = _ema(c, 50)
        pin = MODULES["price_action"][0](df, ctx_for("EURUSD", "H4"), pattern="pin", context="trend")
        eng = MODULES["price_action"][0](df, ctx_for("EURUSD", "H4"), pattern="engulf", context="trend")
        a = atr(df, 14).values
        npin = neng = 0
        for i in range(60, len(df)):
            body, rng = abs(c[i] - o[i]), h[i] - l[i]
            lw, uw = min(o[i], c[i]) - l[i], h[i] - max(o[i], c[i])
            up = c[i] > e50[i] and e50[i] > e50[i - 10]
            dn = c[i] < e50[i] and e50[i] < e50[i - 10]
            bull = rng > 0 and lw > 2 * body and lw > 0.66 * rng and up and l[i] <= l[i - 9:i + 1].min()
            bear = rng > 0 and uw > 2 * body and uw > 0.66 * rng and dn and h[i] >= h[i - 9:i + 1].max()
            want = 1 if bull else -1 if bear else 0
            self.assertEqual(pin["entry"][i], want, i)
            npin += want != 0
            if want:
                self.assertAlmostEqual(pin["target"][i] - c[i], 2.0 * (c[i] - pin["stop"][i]), places=9)
            beng = c[i] > o[i] and o[i - 1] > c[i - 1] and c[i] >= o[i - 1] and o[i] <= c[i - 1] and body > 0.5 * a[i] and up and l[i] <= l[i - 9:i + 1].min()
            seng = c[i] < o[i] and o[i - 1] < c[i - 1] and c[i] <= o[i - 1] and o[i] >= c[i - 1] and body > 0.5 * a[i] and dn and h[i] >= h[i - 9:i + 1].max()
            self.assertEqual(eng["entry"][i], 1 if beng else -1 if seng else 0, i)
            neng += beng or seng
        self.assertGreater(npin + neng, 5)

    def test_dow_market_structure(self):
        df = self.h4.iloc[-6000:]
        k = 3
        pos = MODULES["market_structure"][0](df, ctx_for("EURUSD", "H4"), k=k)
        h, l, c = df.high.values, df.low.values, df.close.values
        highs, lows, p, out = [], [], 0.0, np.zeros(len(df))
        for i in range(len(df)):
            j = i - k                                     # фракталът на бар j се потвърждава на бар i = j + k
            if j - k >= 0:
                if h[j] == h[j - k:j + k + 1].max():
                    highs.append(h[j])
                if l[j] == l[j - k:j + k + 1].min():
                    lows.append(l[j])
            if len(highs) >= 2 and len(lows) >= 2:
                up = highs[-1] > highs[-2] and lows[-1] > lows[-2] and c[i] > lows[-1]
                dn = highs[-1] < highs[-2] and lows[-1] < lows[-2] and c[i] < highs[-1]
                if (p > 0 and c[i] < lows[-1]) or (p < 0 and c[i] > highs[-1]):
                    p = 0.0
                if up:
                    p = 1.0
                elif dn:
                    p = -1.0
            out[i] = p
        self.assertGreater((pos == out).mean(), 0.995)

    def test_liquidity_sweep_of_previous_session(self):
        df = self.h1.iloc[-8000:]
        out = MODULES["liquidity"][0](df, ctx_for("EURUSD", "H1"), kind="pdhl", rr=2.0)
        day = D.session_day(df.index)
        g = pd.DataFrame({"h": df.high.values, "l": df.low.values}, index=day).groupby(level=0).agg({"h": "max", "l": "min"})
        prev = g.shift(1)
        ph, pl = prev["h"].reindex(day).values, prev["l"].reindex(day).values
        hr = df.index.hour
        h, l, c = df.high.values, df.low.values, df.close.values
        sess = (hr >= 7) & (hr < 16)
        want = np.where(sess & (l < pl) & (c > pl), 1, np.where(sess & (h > ph) & (c < ph), -1, 0))
        got = out["entry"]
        self.assertGreater(np.abs(want).sum(), 10)
        self.assertGreater((got == want).mean(), 0.999)

    def test_volume_climax_rules(self):
        df = self.h4
        out = MODULES["volume"][0](df, ctx_for("EURUSD", "H4"), mode="climax", rr=2.0)
        v, h, l, c = df.volume.values, df.high.values, df.low.values, df.close.values
        a = atr(df, 14).values
        rel = v / pd.Series(v).rolling(50).mean().values
        for i in range(60, len(df)):
            rng = h[i] - l[i]
            big = rel[i] > 2.5 and rng > 1.5 * a[i - 1]
            lg = big and l[i] <= l[i - 19:i + 1].min() and c[i] > l[i] + 0.5 * rng
            sh = big and h[i] >= h[i - 19:i + 1].max() and c[i] < h[i] - 0.5 * rng
            self.assertEqual(out["entry"][i], 1 if lg else -1 if sh else 0, i)

    @unittest.skipUnless(REAL, "няма данни")
    def test_carry_follows_policy_rate_differential(self):
        macro = D.load_macro()
        df = self.d1
        pos = MODULES["fundamental"][0](df, ctx_for("AUDUSD", "D1", macro=macro), kind="carry")
        rb = macro["policy_AUD"]; rq = macro["policy_USD"]
        diff = (rb[~rb.index.duplicated()].reindex(df.index, method="ffill") - rq[~rq.index.duplicated()].reindex(df.index, method="ffill")).values
        want = np.where(np.abs(diff) > 0.25, np.sign(diff), 0)
        want = np.nan_to_num(want)
        self.assertGreater((pos == want).mean(), 0.999)

    @unittest.skipUnless(REAL, "няма данни")
    def test_cot_index_briese(self):
        cot = D.load_cot()
        df = self.d1
        pos = MODULES["cot"][0](df, ctx_for("EURUSD", "D1", cot=cot), kind="index", hi=80)
        x = cot["EUR"]["comm"]
        mn, mx = x.rolling(156, min_periods=104).min(), x.rolling(156, min_periods=104).max()
        ix = 100 * (x - mn) / (mx - mn)
        sig = pd.Series(np.where(ix > 80, 1, np.where(ix < 20, -1, 0)), index=x.index).where(~ix.isna(), 0)
        want = sig[~sig.index.duplicated()].reindex(df.index, method="ffill").fillna(0).values
        self.assertGreater((pos == want).mean(), 0.999)
        self.assertGreater(np.abs(want).sum(), 20)

    def test_news_surprise_direction(self):
        h1 = synth_h1(days=20)
        t = pd.Timestamp(h1.index[100]).timestamp() + 30 * 60          # 13:30 в средата на бара
        cal = [{"t": t, "cur": "USD", "impact": "high", "name": "Non-Farm Employment Change", "actual": "250K", "forecast": "180K"},
               {"t": t + 5 * 3600, "cur": "USD", "impact": "high", "name": "Unemployment Rate", "actual": "4.5%", "forecast": "4.1%"},
               {"t": t + 9 * 3600, "cur": "USD", "impact": "high", "name": "CPI m/m", "actual": "0.31%", "forecast": "0.30%"}]
        pos = MODULES["news"][0](h1, ctx_for("EURUSD", "H1", cal=cal), mode="follow", n=4)
        self.assertEqual(pos[100:104].tolist(), [-1, -1, -1, -1])      # силен NFP -> USD нагоре -> EUR/USD надолу
        self.assertEqual(pos[105:109].tolist(), [1, 1, 1, 1])          # висока безработица = слаб USD
        self.assertEqual(pos[109:113].tolist(), [0, 0, 0, 0])          # изненада под прага (0.01 п.п.)

    def test_pairs_trade_only_when_cointegrated(self):
        h1 = synth_h1(days=900, seed=5)
        rng = np.random.default_rng(9)
        x = np.log(h1.close.values)
        noise = np.zeros(len(x))
        for i in range(1, len(x)):                                   # стационарно отклонение (AR(1))
            noise[i] = 0.995 * noise[i - 1] + rng.normal(0, 0.0004)
        y = h1.copy()
        y["close"] = np.exp(x + noise)
        y["open"] = np.r_[y.close.values[0], y.close.values[:-1]]
        y["high"] = np.maximum(y.open, y.close); y["low"] = np.minimum(y.open, y.close)
        d1x, d1y = D.resample(h1, "H4"), D.resample(y, "H4")
        pos = MODULES["correlation"][0](d1y, ctx_for("EURUSD", "H4", {"GBPUSD": d1x}), z_in=2.0, form=250)
        self.assertGreater((pos != 0).mean(), 0.02, "не търгува коинтегрирана двойка")
        rw = synth_h1(days=900, seed=77)                             # независима двойка (не е коинтегрирана)
        pos2 = MODULES["correlation"][0](D.resample(rw, "H4"), ctx_for("EURUSD", "H4", {"GBPUSD": d1x}), z_in=2.0, form=250)
        self.assertLess((pos2 != 0).mean(), (pos != 0).mean())


# ======================================================================= 5. Независим бектест
@unittest.skipUnless(REAL, "няма данни")
class TestIndependentBacktest(unittest.TestCase):
    def test_daily_trend_system_matches_independent_code(self):
        h1 = real_h1("EURUSD", 40000)
        d1 = D.resample(h1, "D1")
        fn = MODULES["trend"][0]
        tgt, pos, xpx, new = ST.compute(fn, dict(fast=20, slow=50), d1, ctx_for("EURUSD", "D1"), h1, "D1")
        with FlatSwap(0.0):
            r = bt.run(h1, tgt, "EURUSD", cost_mult=0.0)
        eng = bt.daily(h1.index, np.sign(r["pos"]) * np.r_[h1.open.values[1:] / h1.open.values[:-1] - 1, 0.0])
        # независимо: дневни затваряния, позицията от вчерашния сигнал, доходност от затваряне до затваряне
        c = d1.close.values
        f, s = _ema(c, 20), _ema(c, 50)
        from .indicators import adx
        a = adx(d1, 14).values
        p = _machine((f > s) & (a > 20), (f < s) & (a > 20), f < s, f > s)
        ind = pd.Series(np.r_[0, p[:-1]] * np.r_[0, c[1:] / c[:-1] - 1], index=d1.index)
        j = pd.concat([eng, ind], axis=1, keys=["eng", "ind"]).dropna()
        j = j[j.index >= j.index[0] + pd.Timedelta(days=120)]
        corr = j["eng"].corr(j["ind"])
        self.assertGreater(corr, 0.9, f"корелация {corr:.3f}")
        self.assertLess(abs(j["eng"].sum() - j["ind"].sum()), 0.05 + 0.1 * abs(j["ind"].sum()))


# ======================================================================= 6. Контроли: открива ли предимство, отхвърля ли шум
def _pool_streams(markets, m="trend", tf="D1", params=dict(fast=20, slow=50), key="fast=20,slow=50"):
    from .research import daily_frame, pool
    per = {}
    for sym, h1 in markets.items():
        tfd = D.resample(h1, tf)
        tgt, pos, xpx, new = ST.compute(MODULES[m][0], params, tfd, ctx_for(sym, tf), h1, tf)
        r = bt.run(h1, tgt, "EURUSD", exit_px=xpx, new=new)
        per[sym] = daily_frame(h1.index, r, R.classify(h1))
    return {(m, tf, key): pool(list(per.values()))}, {(m, tf, key): per}


def _trend_market(seed, strength):
    def drift(n, rng):
        z = np.zeros(n)
        for i in range(1, n):                     # бавен, устойчив тренд (AR(1) на дрейфа)
            z[i] = 0.9995 * z[i - 1] + rng.normal(0, 1)
        return strength * z / z.std() * (0.006 / np.sqrt(24))
    return synth_h1(days=2200, seed=seed, start="2017-01-02", drift=drift if strength else None)


class TestControls(unittest.TestCase):
    def test_planted_trend_edge_is_detected(self):
        mk = {f"S{i}": _trend_market(100 + i, 0.25) for i in range(4)}
        pooled, per = _pool_streams(mk)
        t0, t1 = pooled[next(iter(pooled))].index[300], pooled[next(iter(pooled))].index[-1]
        model = F.fit(pooled, per, {("trend", "D1"): True}, t0, t1, t_min=F.bonferroni_t(29))
        self.assertEqual(len(model["streams"]), 1, f"заложеното предимство не е открито: {model['rejected']}")

    def test_pure_noise_is_rejected_by_strict_gate(self):
        admitted_strict = admitted_loose = 0
        for seed in range(8):
            mk = {f"S{i}": _trend_market(500 + 10 * seed + i, 0.0) for i in range(4)}
            pooled, per = _pool_streams(mk)
            d = pooled[next(iter(pooled))]
            t0, t1 = d.index[300], d.index[300 + 3 * 260]
            admitted_strict += len(F.fit(pooled, per, {("trend", "D1"): True}, t0, t1, t_min=F.bonferroni_t(29))["streams"])
            admitted_loose += len(F.fit(pooled, per, {("trend", "D1"): True}, t0, t1, t_min=F.T_MIN)["streams"])
        self.assertEqual(admitted_strict, 0, "строгият праг пуска чист шум")
        print(f"\n   шум: строг праг пусна {admitted_strict}/8, стар праг t>=1 пусна {admitted_loose}/8", file=sys.stderr)


# ======================================================================= 6б. Forward testing
class TestForward(unittest.TestCase):
    def test_forecast_is_scored_only_on_the_next_bar_with_costs(self):
        from . import forward as FW
        st = {"stats": {}, "last": {}, "n_sym": 1}
        a1 = {"EURUSD": {"t": "2026-12-08 10:00:00+00:00", "close": 1.1000, "target": 1, "regime": "x",
                         "votes": [{"module": "trend", "tf": "D1", "vote": -1}]}}
        a2 = {"EURUSD": {"t": "2026-12-08 11:00:00+00:00", "close": 1.1011, "target": 1, "regime": "x",
                         "votes": [{"module": "trend", "tf": "D1", "vote": -1}]}}
        sp = {"EURUSD": 0.0001}
        r1 = FW.update(st, FW.forecasts(a1), sp, pd.Timestamp("2026-12-08 11:05", tz="UTC"))
        self.assertEqual(r1["items"], [], "прогнозата не може да се оцени преди следващата свещ")
        r2 = FW.update(st, FW.forecasts(a2), sp, pd.Timestamp("2026-12-08 12:05", tz="UTC"))
        self.assertEqual(len(r2["items"]), 1)
        hc = (0.0001 / 2 + C.EXTRA["EURUSD"]) / 1.1 * 1e4             # входът се плаща веднъж
        ret = (1.1011 / 1.1 - 1) * 1e4
        self.assertAlmostEqual(st["stats"][FW.ENGINE]["net_bps"], ret - hc, places=2)
        self.assertAlmostEqual(st["stats"]["trend D1"]["net_bps"], -ret - hc, places=2)
        self.assertEqual(st["stats"][FW.ENGINE]["hits"], 1)
        self.assertEqual(st["stats"]["trend D1"]["hits"], 0)
        self.assertAlmostEqual(r2["port"][FW.ENGINE], ret - hc, places=2)     # 1 инструмент: портфейлът = него
        self.assertAlmostEqual({x["source"]: x for x in FW.summary(st)}[FW.ENGINE]["p_net"], ret - hc, places=1)
        r3 = FW.update(st, FW.forecasts(a2), sp, pd.Timestamp("2026-12-08 12:35", tz="UTC"))
        self.assertEqual(r3["items"], [], "същата свещ не се оценява втори път")


class TestSim(unittest.TestCase):
    def test_accounts_match_forward_and_trades_pay_costs_on_entry_and_exit(self):
        from . import forward as FW
        from . import sim as SIM
        sp = 0.0002
        st = {"stats": {}, "last": {}, "n_sym": 1}
        acc = {}
        path = [(1.1000, 1), (1.1022, 1), (1.1011, -1), (1.1033, 0), (1.1044, 0)]   # (цена, посока на агента)
        for i, (px, d) in enumerate(path):
            t = pd.Timestamp("2026-12-08 10:00", tz="UTC") + pd.Timedelta(hours=i)
            a = {"EURUSD": {"t": str(t), "close": px, "target": 0, "regime": "x", "votes": [{"module": "trend", "tf": "H1", "vote": d}]}}
            row = FW.update(st, FW.forecasts(a), {"EURUSD": sp}, t + pd.Timedelta(minutes=65))
            SIM.apply_row(acc, row, lambda s, t: sp)
        a = acc["accounts"]["trend H1"]
        hc = FW.half_cost_bps("EURUSD", 1.1, sp)
        self.assertEqual(a["n"], 2, "две сделки: дълга и къса")
        self.assertFalse(a["open"], "агентът е неутрален - няма отворени позиции")
        t1, t2 = a["trades"]
        self.assertAlmostEqual(t1["gross"], (1.1022 / 1.1 - 1 + 1.1011 / 1.1022 - 1) * 1e4, places=1)
        self.assertAlmostEqual(t1["cost"], hc + FW.half_cost_bps("EURUSD", 1.1011, sp), places=2)
        self.assertEqual(t2["dir"], -1)
        self.assertAlmostEqual(t2["net"], -(1.1033 / 1.1011 - 1) * 1e4 - t2["cost"], places=1)
        psum = {x["source"]: x for x in FW.summary(st)}["trend H1"]["p_net"]
        self.assertAlmostEqual(SIM.equity_bps(a, 1), psum, places=1)    # сметката = forward теста
        self.assertAlmostEqual(a["net"], t1["net"] + t2["net"], places=2)

    def test_same_bar_keeps_the_pending_cost(self):
        from . import forward as FW
        st = {"stats": {}, "last": {}, "n_sym": 1}
        t = "2026-12-08 10:00:00+00:00"
        a = {"EURUSD": {"t": t, "close": 1.1, "target": 1, "regime": "x", "votes": []}}
        FW.update(st, FW.forecasts(a), {"EURUSD": 0.0002}, pd.Timestamp("2026-12-08 11:05", tz="UTC"))
        c0 = dict(st["last"]["EURUSD"]["cost"])
        FW.update(st, FW.forecasts(a), {"EURUSD": 0.0002}, pd.Timestamp("2026-12-08 12:05", tz="UTC"))   # няма нова свещ
        self.assertEqual(st["last"]["EURUSD"]["cost"], c0, "разходът за входа не бива да се губи")
        self.assertGreater(c0[FW.ENGINE], 0)


# ======================================================================= 7. Данни
@unittest.skipUnless(REAL, "няма данни")
class TestData(unittest.TestCase):
    def test_bars_are_hourly_sorted_unique_and_sane(self):
        for sym in D.available():
            x = real_h1(sym)
            self.assertTrue(x.index.is_monotonic_increasing and x.index.is_unique, sym)
            self.assertTrue((x.index.minute == 0).all(), sym)
            self.assertTrue((x.high >= x.low).all(), sym)
            self.assertTrue((x.spread > 0).all(), sym)
            self.assertLess(x.index[-1], pd.Timestamp.now(tz="UTC"), "бар от бъдещето")

    def test_timestamps_are_utc_known_events(self):
        """Времевите печати са реално UTC: най-голямото движение в първия петък на месеца е в часа на
        NFP (8:30 Ню Йорк), а при Nasdaq - в часа на отварянето (9:30 Ню Йорк), и при лятно, и при зимно време.
        Грешна часова зона или изместване с час би преместило пика."""
        x = real_h1("EURUSD")
        ny = x.index.tz_convert("America/New_York")
        r = pd.Series(np.abs(np.log(x.close.values[1:] / x.close.values[:-1])), index=x.index[1:])
        m = (ny[1:].dayofweek == 4) & (ny[1:].day <= 7)
        by_h = r[m].groupby(ny[1:][m].hour).median()
        self.assertEqual(int(by_h.idxmax()), 8, f"пикът на NFP е в {by_h.idxmax()}:00 Ню Йорк, а не в 8:00")
        self.assertGreater(by_h[8], 2 * by_h.loc[0:6].median())
        if "NAS100" in D.available():
            n = real_h1("NAS100")
            nyn = n.index.tz_convert("America/New_York")
            rn = pd.Series(np.abs(np.log(n.close.values[1:] / n.close.values[:-1])), index=n.index[1:])
            bn = rn.groupby(nyn[1:].hour).median()
            self.assertIn(int(bn.idxmax()), (9, 10), f"пикът на Nasdaq е в {bn.idxmax()}:00 Ню Йорк")
            self.assertGreater(bn[9], 2 * bn[0])

    @unittest.skipUnless(os.environ.get("FX_TEST_FRESH") == "1", "само в GitHub Actions след сваляне")
    def test_data_is_fresh_on_weekdays(self):
        now = pd.Timestamp.now(tz="UTC")
        sd = D.session_day(pd.DatetimeIndex([now - pd.Timedelta("3h")]))[0]
        if sd.dayofweek >= 5 or (sd.month, sd.day) in ((12, 25), (12, 26), (1, 1), (1, 2)):
            self.skipTest("уикенд/празник - пазарът е затворен")
        for sym in D.available():
            age = (now - real_h1(sym).index[-1]).total_seconds() / 3600
            self.assertLess(age, 4, f"{sym}: последната свещ е отпреди {age:.1f} ч")


# ======================================================================= отчет за таблото
GROUPS = {
    "TestTimeIndex": "Времеви индекси", "TestExecution": "Изпълнение и разходи",
    "TestNoLookAheadAndLiveParity": "Без поглед в бъдещето / на живо = бектест",
    "TestMethodology": "Вярност към оригиналните методологии", "TestIndependentBacktest": "Независим бектест",
    "TestControls": "Положителна и отрицателна контрола", "TestData": "Пазарни данни",
    "TestForward": "Forward testing",
    "TestSim": "Виртуални сметки (симулатор)",
}
LABELS = {
    "test_d1_sessions_have_no_weekend_stubs": "Дневните свещи са по търговски сесии (~260 на година, без събота/неделя)",
    "test_sunday_evening_belongs_to_monday": "Неделната вечер (след 17:00 Ню Йорк) е част от понеделник",
    "test_incomplete_last_bar_is_dropped": "Недовършената последна H4/D1 свещ не се използва",
    "test_tf_decision_known_only_at_close": "Решението на H4/D1 свещ се вижда едва при затварянето ѝ",
    "test_daily_pnl_uses_sessions": "Дневната печалба/загуба се брои по търговски дни",
    "test_long_round_trip_matches_real_fills": "Дълга сделка = ръчна сметка с ask/bid и допълнителен разход",
    "test_short_round_trip_matches_real_fills": "Къса сделка = ръчна сметка с ask/bid и допълнителен разход",
    "test_financing_flat_and_rates": "Суапът се начислява точно за времето в позиция",
    "test_zero_costs_equal_gross": "При нулеви разходи нетното = брутното",
    "test_stop_gap_fills_at_open_not_at_stop": "Гап през стопа се изпълнява на отварянето, не на стопа",
    "test_short_stop_triggers_on_ask": "Стопът на къса позиция се проверява по ask (bid + спред)",
    "test_open_trade_at_data_end_is_the_live_decision": "Отворена сделка в края на данните = решението на живо",
    "test_swap_follows_rate_differential": "Суапът следва лихвената разлика (USDJPY, злато)",
    "test_no_lookahead_every_module": "Нито един модул не гледа в бъдещето (отрязана история)",
    "test_live_decision_equals_backtest_every_module": "Решението на живо = решението в бектеста за всеки модул",
    "test_regime_live_equals_backtest": "Режимът на пазара на живо = в бектеста",
    "test_turtle_breakout_rules": "Пробив (Turtle 20/10, 55/20) - правилата съвпадат с независим код",
    "test_tsmom_monthly_sign_of_12m_return": "Моментум (TSMOM) - знак на 12-месечната доходност, месечно",
    "test_connors_rsi2_rules": "Връщане към средното (Connors RSI(2)) - правилата съвпадат",
    "test_bollinger_rules": "Болинджър ленти - правилата съвпадат",
    "test_ema_cross_trend_rules": "Тренд (EMA + ADX) - правилата съвпадат",
    "test_pin_bar_and_engulfing_definitions": "Свещни модели (пин бар, поглъщане) - дефинициите съвпадат",
    "test_dow_market_structure": "Пазарна структура (по-високи върхове/дъна) - съвпада",
    "test_liquidity_sweep_of_previous_session": "Ликвидност (пробив на предишния ден и връщане) - съвпада",
    "test_volume_climax_rules": "Обемен климакс - правилата съвпадат",
    "test_carry_follows_policy_rate_differential": "Кери - посоката следва разликата в лихвите",
    "test_cot_index_briese": "COT индекс (Briese) - съвпада",
    "test_news_surprise_direction": "Новини - посоката следва изненадата спрямо прогнозата",
    "test_pairs_trade_only_when_cointegrated": "Двойки - търгува само при коинтеграция",
    "test_daily_trend_system_matches_independent_code": "Двигателят = независимо написан бектест (корелация > 0.9)",
    "test_planted_trend_edge_is_detected": "Заложено реално предимство се открива (положителна контрола)",
    "test_pure_noise_is_rejected_by_strict_gate": "Чист шум НЕ минава строгия праг (отрицателна контрола)",
    "test_forecast_is_scored_only_on_the_next_bar_with_costs": "Прогнозата се оценява едва на следващата свещ, с разходите",
    "test_accounts_match_forward_and_trades_pay_costs_on_entry_and_exit": "Сметките съвпадат с forward теста; всяка сделка плаща вход и изход",
    "test_same_bar_keeps_the_pending_cost": "Час без нова свещ не губи чакащия разход",
    "test_bars_are_hourly_sorted_unique_and_sane": "Свещите са часови, подредени, без дубликати",
    "test_data_is_fresh_on_weekdays": "Данните са свежи (под 4 часа в работен ден)",
    "test_timestamps_are_utc_known_events": "Часовете са верни: пикът е в часа на NFP (8:30 Н.Й.) и отварянето на Nasdaq (9:30 Н.Й.)",
}


class _Collect(unittest.TextTestResult):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.rows = []

    def _row(self, test, status, msg=""):
        cls, name = type(test).__name__, getattr(test, "_testMethodName", str(test))
        self.rows.append({"group": GROUPS.get(cls, cls), "test": name, "label": LABELS.get(name, name),
                          "status": status, "msg": str(msg)[-400:]})

    def addSuccess(self, test):
        super().addSuccess(test); self._row(test, "ok")

    def addFailure(self, test, err):
        super().addFailure(test, err); self._row(test, "fail", err[1])

    def addError(self, test, err):
        super().addError(test, err); self._row(test, "error", err[1])

    def addSkip(self, test, reason):
        super().addSkip(test, reason); self._row(test, "skip", reason)


def main(argv):
    import json
    import time
    out = None
    if "--json" in argv:
        i = argv.index("--json"); out = argv[i + 1]; argv = argv[:i] + argv[i + 2:]
    names = [a for a in argv if not a.startswith("-")]
    loader = unittest.defaultTestLoader
    mod = sys.modules[__name__]
    suite = loader.loadTestsFromNames(names, mod) if names else loader.loadTestsFromModule(mod)
    t0 = time.time()
    res = unittest.TextTestRunner(verbosity=2, resultclass=_Collect).run(suite)
    if out:
        st = [r["status"] for r in res.rows]
        rep = {"time": pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d %H:%M UTC"), "seconds": round(time.time() - t0, 1),
               "passed": st.count("ok"), "failed": st.count("fail") + st.count("error"), "skipped": st.count("skip"),
               "real_data": REAL, "tests": res.rows}
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=1)
    return 0 if res.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
