"""Проверки:  python -m swing.tests

1. Волум профил на ръчно сметнат пример.
2. Изходи: стоп преди цел, скок през стопа, цел чак след първия ден, край на 4-тата сесия.
3. Живият бот, пуснат на стъпки в миналото, влиза точно като бектеста (без поглед напред).
4. Акции с измислени данни: слаби финанси и близък отчет спират покупката.
5. Правилата от урока намират сделката, която авторът показва.
6. Втората сметка повтаря сделка от теста.
7. Скалперът, пуснат на стъпки в миналото, прави същите сделки като теста, и спазва риска, броя сделки и новините.
"""
import numpy as np
import pandas as pd

from .bot import Bot, new_state
from .strategy import volume_profile, walk_exit

D = [pd.Timestamp(f"2026-01-0{i}", tz="UTC") for i in range(5, 9)]


def test_profile():
    poc, vah, val = volume_profile([10, 6, 6], [0, 5, 5], [10, 40, 40], bins=10)
    assert poc == 5.5 and val <= 5 and vah >= 6, (poc, vah, val)
    assert volume_profile([1, 2], [0, 1], [0, 0]) is None


def test_exits():
    f = lambda bars, days, **k: walk_exit(bars, days, 1, 95, 110, D[1], D[3], **k)
    assert f([(100, 111, 94, 100, 0)], D[:1]) == (0, 95, "стоп")
    assert f([(100, 111, 99, 105, 0), (105, 111, 100, 106, 0)], D[:2]) == (1, 110, "цел")          # целта в ден 1 не важи
    assert f([(100, 101, 99, 100, 0), (90, 91, 89, 90, 0)], D[:2]) == (1, 90, "стоп със скок")
    four = [(100, 101, 99, 100 + i, 0) for i in range(4)]
    assert f(four, D) == (3, 103, "време")
    assert f(four, D, closed=False) is None                                                         # сесията още тече
    assert walk_exit([(100, 104, 99, 100, 2)], D[:1], -1, 105, 90, D[1], D[3]) == (0, 105, "стоп")  # късата плаща ask


def test_replay(start="2026-06-01"):
    from fx_engine.data import load_macro
    from .backtest import load, simulate
    syms = {"XAUUSD": "GOLD", "NAS100": "NASDAQ"}
    data = {s: load(s) for s in syms}

    class Past:
        def futures(self, y):
            h = data[y][0][["open", "high", "low", "close", "volume"]]
            return h[(h.index < self.now) & (h.index >= self.now - pd.Timedelta(days=730))]

    feed, t0 = Past(), pd.Timestamp(start, tz="UTC")
    end = min(d[0].index[-1] for d in data.values())
    st = new_state(t0)
    st["balance"] = 1e6
    fut = {v: (k, v) for k, v in syms.items()}
    for now in pd.date_range(t0, end, freq="6h"):
        feed.now = now + pd.Timedelta(minutes=20)
        Bot(st, feed, feed.now).step(futures=fut, stocks=[])
    live = {(t["sym"], pd.Timestamp(t["entry_t"]), pd.Timestamp(t["exit_t"]), t["side"], t["setup"], t["why"]) for t in st["trades"]}
    past, rate = set(), load_macro()["rate3m_USD"]
    for s, d in data.items():
        for r in simulate(s, *d, rate).itertuples():
            past.add((syms[s], pd.Timestamp(r.entry_t), pd.Timestamp(r.exit_t), r.side, r.setup, r.why))
    lo, hi = t0 + pd.Timedelta(days=12), end - pd.Timedelta(days=8)
    a, b = ({x for x in q if lo < x[1] < hi} for q in (live, past))
    print(f"  живо {len(a)}, бектест {len(b)}, еднакви {len(a & b)}")
    for x in sorted(a ^ b, key=lambda x: x[1]):
        print("   само", "живо" if x in a else "бектест", x)
    return a, b


def test_stocks():
    rng = np.random.default_rng(3)
    days = pd.bdate_range("2025-01-01", periods=420)
    c = 100 * np.exp(np.cumsum(np.r_[rng.normal(0.0015, 0.008, 416), [-0.012, -0.013, -0.012, -0.012]]))
    o = np.r_[100, c[:-1]]
    d = pd.DataFrame(dict(open=o, high=np.maximum(o, c) * 1.004, low=np.minimum(o, c) * 0.996, close=c, volume=1e6),
                     index=days.tz_localize("America/New_York"))
    hours, rows = [], []
    for k, day in enumerate(days[-40:]):
        r = d.iloc[len(d) - 40 + k]
        for j in range(7):
            hours.append(day + pd.Timedelta(hours=9 + j, minutes=30))
            rows.append((r.open, r.high, r.low, r.close, 1e5))
    h = pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=pd.DatetimeIndex(hours).tz_localize("America/New_York"))
    good = dict(currentPrice=100, forwardPE=14, returnOnEquity=.3, operatingMargins=.3, profitMargins=.2, revenueGrowth=.2,
                earningsGrowth=.3, debtToEquity=30, currentRatio=2, shortName="Тест")
    now = d.index[-1].tz_convert("UTC") + pd.Timedelta(hours=22)

    def run(info, earn=None):
        class F:
            def many(self, s, period, interval):
                return {x: d if interval == "1d" else h.tz_convert("UTC") for x in s}

            def company(self, s):
                return dict(info=info, nextEarnings=earn)
        s = Bot(new_state(now), F(), now).step(futures={}, stocks=["TST"])
        assert not s["errors"], s["errors"]
        return s
    ok = run(good)
    print("  ", ok["scan"][0]["near"], ok["scan"][0]["checks"], ok["signals"][:1])
    assert len(ok["pending"]) == 1
    bad = run({**good, "forwardPE": 60, "returnOnEquity": -.1, "operatingMargins": -.1, "profitMargins": -.1, "revenueGrowth": -.1, "earningsGrowth": -.3})
    assert not bad["pending"] and "финанси" in bad["signals"][0]["status"]
    near = run(good, str((now + pd.Timedelta(days=3)).date()))
    assert not near["pending"] and "отчет" in near["signals"][0]["status"]


def test_lesson():
    """Правилата от урока намират сделката на автора: USD/JPY 4ч, 27.02.2026, вход 156.07, стоп ~155.53, цел ~156.80."""
    from fx_engine.data import load_h1, resample
    from .lesson import signals
    d = resample(load_h1("USDJPY"), "H4")
    i = d.index.get_loc(pd.Timestamp("2026-02-27 06:00", tz="UTC"))
    hit = [x for x in signals(*[d[k].values for k in ("open", "high", "low", "close")]) if x[0] == i and x[2] == "канал"]
    assert len(hit) == 1 and hit[0][1] == 1 and abs(hit[0][3] - 155.527) < 0.05 and abs(hit[0][4] - 156.798) < 0.05, hit


def test_lesson_bot():
    """Втората сметка минава през чакане, вход и изход и стига до същия резултат като теста (злато, 10.11.2026)."""
    from fx_engine.data import load_h1
    from . import lesson_bot as L
    g = load_h1("XAUUSD")[L.COLS]
    g = g[g.index > "2025-01-01"]

    class Feed:
        def futures(self, _):
            return g[g.index < self.now]
    f, s = Feed(), L.new_state(pd.Timestamp("2026-11-10", tz="UTC"))
    seen = []
    for now in pd.date_range("2026-11-10 14:20", "2026-11-17 14:20", freq="4h", tz="UTC"):
        f.now = now
        L.LessonBot(s, f, now).step(futures={"GOLD": ("GC=F", "Злато")}, stocks=[])
        seen.append((len(s["pending"]), len(s["positions"]), len(s["trades"])))
    assert (1, 0, 0) in seen and (0, 1, 0) in seen and seen[-1] == (0, 0, 1) and not s["errors"], (seen, s["errors"])
    h, b, days = L.prepare(g, "future", g.index[-1] + pd.Timedelta(hours=1))
    want = [x for x in L.simulate(h, b, days, "future") if x["t"] >= pd.Timestamp("2026-11-10", tz="UTC")][0]
    t = s["trades"][0]
    assert t["entry_t"] == want["t"].isoformat() and abs(t["R"] - want["R"]) < 0.01 and t["amount"] <= 400 and t["risk"] <= 10.01, (t, want)
    assert abs(s["balance"] - 1000 - t["pnl"]) < 0.01


def test_scalp(start="2026-09-01", end="2026-10-10"):
    import m5_cache
    from . import scalp_bot as B
    from .scalp import signals
    from .scalp_test import Market
    b = m5_cache.load(pd.Timestamp("2026-05-01").timestamp(), pd.Timestamp(end).timestamp())
    a = np.array([[x["t"], x["o"], x["h"], x["l"], x["c"]] for x in b])
    t0, t1 = int(pd.Timestamp(start).timestamp()), int(a[-1, 0]) - 86400
    m = Market("GOLD", a)
    news = [dict(t=int(m.t[i + 1]) + 600, cur="USD", impact="high") for i, *_ in signals(m.t, m.o, m.h, m.l, m.c)[::7]]

    class Past:
        def bars(self, y):
            if y != "GC=F":
                raise ValueError("няма данни")
            return a[(a[:, 0] < self.now) & (a[:, 0] >= self.now - 60 * 86400)]

    feed, live = Past(), B.new_state(t0)
    for now in range(t0, t1, 5400):                                  # проверка на час и половина, за да не зависи от часа ѝ
        feed.now = now
        B.step(live, feed, now, news)
    past = B.new_state(t0)
    ev = sorted((int(m.t[i + 1]), "GOLD", i, *x) for i, *x in signals(m.t, m.o, m.h, m.l, m.c) if i + 1 < len(m.t) and t0 <= m.t[i + 1] < t1 - 86400)
    B.advance(past, {"GOLD": m}, ev, B.red(news))
    B.settle(past, {"GOLD": m})
    key = lambda s: [(x["entry_t"], x["side"], x["setup"], x["exit_t"], x["why"], x["pnl"]) for x in s["trades"] if x["entry_t"] < B.iso(t1 - 86400)]
    assert len(key(past)) > 15 and key(live) == key(past), (len(key(live)), len(key(past)), set(key(live)) ^ set(key(past)))
    bal = B.START
    for x in live["trades"]:
        assert x["risk"] <= bal * B.RISK * 1.001 + 0.01 and x["pnl"] >= -x["risk"] * 1.6, x     # при скок загубата може да е малко над риска
        assert not B.near_news(B.red(news), "GOLD", pd.Timestamp(x["entry_t"]).timestamp())
        bal += x["pnl"]
    assert abs(bal - live["balance"]) < 0.05
    days = pd.Series([x["entry_t"][:10] for x in live["trades"]]).value_counts()
    assert days.max() <= B.MAX_DAY
    print("скалпер:", len(key(past)), "сделки еднакви на живо и в теста")


if __name__ == "__main__":
    for t in (test_profile, test_exits, test_stocks, test_lesson, test_lesson_bot, test_scalp, test_replay):
        print(t.__name__)
        r = t()
        if t is test_replay:
            entries = lambda q: {(x[0], x[1], x[3], x[4]) for x in q}
            assert entries(r[0]) == entries(r[1]), "входовете се разминават с бектеста"
            # живият бот ползва фиксиран разход, бектестът - измерен спред, затова стопът е на центове разлика
            assert len(r[0] & r[1]) >= 0.9 * len(r[1]), "изходите се разминават с бектеста"
    print("всички проверки минават")
