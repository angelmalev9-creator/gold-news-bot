"""Проверки:  python -m swing.tests

1. Волум профил на ръчно сметнат пример.
2. Изходи: стоп преди цел, скок през стопа, цел чак след първия ден, край на 4-тата сесия.
3. Живият бот, пуснат на стъпки в миналото, влиза точно като бектеста (без поглед напред).
4. Акции с измислени данни: слаби финанси и близък отчет спират покупката.
5. Правилата от урока намират сделката, която авторът показва.
6. Втората сметка повтаря сделка от теста.
7. Скалперът, пуснат на стъпки в миналото, сам избира акциите за деня, прави същите сделки като теста и спазва риска и броя сделки.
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


def test_scalp(start="2026-09-14", end="2026-10-03"):
    """Индексното правило върху златото (има го в хранилището) и 30 измислени акции, от които ботът сам избира тези в игра."""
    import m5_cache
    from . import rush, scalp_bot as B
    from .scalp_test import hours
    b = m5_cache.load(pd.Timestamp("2026-07-20").timestamp(), pd.Timestamp(end).timestamp())
    g = np.array([[x["t"], x["o"], x["h"], x["l"], x["c"], 1.0] for x in b])
    rng, D = np.random.default_rng(8), {"GC=F": g}
    t = np.arange(int(g[0, 0]), int(g[-1, 0]), 300)
    ny = hours(t, rush.NY)
    t = t[(ny >= 9.5) & (ny < 16) & (pd.to_datetime(t, unit="s").dayofweek < 5)]
    for k in range(30):
        day = np.cumsum(hours(t, rush.NY) < 9.55)
        hot = rng.choice([1.0, 4.0], day.max() + 1, p=[0.7, 0.3])[day]
        c = 80 * np.exp(np.cumsum(rng.normal(0, 0.0015, len(t)) * np.sqrt(hot)))
        o, w = np.r_[c[0], c[:-1]], abs(rng.normal(0, 0.001, (2, len(t)))) * 80
        D[f"S{k}"] = np.c_[t, o, np.maximum(o, c) + w[0], np.minimum(o, c) - w[1], c, rng.uniform(1, 2, len(t)) * 3e4 * hot]
    uni, index = [f"S{k}" for k in range(30)], {"GOLD": ("GC=F", "Злато")}

    class Past:
        def many(self, syms, period):
            n = {"10d": 14, "1mo": 31}[period] * 86400
            return {s: D[s][(D[s][:, 0] < self.now) & (D[s][:, 0] >= self.now - n)] for s in syms}

    old, rush.SLOTS = rush.SLOTS, (1, 1, 1, 2, 3, 3, 3)             # да има и слаби, и силни графики
    feed, t0, t1 = Past(), int(pd.Timestamp(start).timestamp()), int(g[-1, 0]) - 2 * 86400
    live, past = B.new_state(t0), B.new_state(t0)
    for now in range(t0, t1, 2700):
        feed.now = now
        B.step(live, feed, now, uni, index)
    S = {s: rush.Stock(s, D[s]) for s in uni}
    days = {}
    for d, L in rush.in_play({s: rush.Stock(s, D[s]) for s in uni}).items():
        for s, _ in L:
            days.setdefault(s, set()).add(d)
    M = {"GOLD": rush.Index("GOLD", g), **S}
    ev = [(int(m.t[i + 1]), n, i, *x) for n, m in M.items() for i, *x in rush.signals(m, "index" if n == "GOLD" else "stock", days.get(n, set())) if i + 1 < len(m.t)]
    B.advance(past, M, sorted((e for e in ev if t0 <= e[0] < t1 - 90000), key=lambda e: (e[0], e[1])))
    B.settle(past, M)
    key = lambda s: {(x["sym"], x["entry_t"], x["side"], x["exit_t"], x["why"]) for x in s["trades"] if x["entry_t"] < B.iso(t1 - 90000)}
    a, b = key(live), key(past)
    assert {x[4] for x in b} == {"стоп", "цел", "време"} and any(x[0] == "GOLD" for x in b) and len(b) > 60, len(b)
    assert a == b, (len(a), len(b), sorted(a ^ b)[:6])
    bal = B.START
    for x in live["trades"]:
        assert x["risk"] <= bal * 1.1 * B.RISK[x["setup"]] + 0.01, x
    per = pd.Series([x["entry_t"][:10] for x in live["trades"]]).value_counts()
    rush.SLOTS = old
    assert all(len(x["read"]) <= 6 for x in live["trades"] if x["sym"] == "GOLD") and [x["read"] for x in live["trades"] if x["sym"] == "GOLD"] == [x["read"] for x in past["trades"] if x["sym"] == "GOLD"]
    g1 = [(x["entry_t"], x["exit_t"]) for x in live["trades"] if x["sym"] == "GOLD"]
    most = max(sum(a <= e < b for a, b in g1) for e, _ in g1)
    assert 2 <= most <= 3, most
    assert per.max() <= B.LIMITS["day"] and not live["errors"]
    print(f"скалпер: {len(b)} сделки, еднакви на живо и в теста, {per.min()}-{per.max()} на ден")


def test_carmine():
    """Сигнал, сметнат само до дадена свещ, е същият като при целите данни: правилата не гледат напред."""
    from . import carmine
    rng = np.random.default_rng(3)
    t = np.arange(pd.Timestamp("2026-01-05", tz="UTC").timestamp(), pd.Timestamp("2026-01-31", tz="UTC").timestamp(), 300).astype(int)
    c = 7000 + np.cumsum(rng.normal(0, 5, len(t)))
    o = np.r_[c[0], c[:-1]]
    h, l = np.maximum(o, c) + rng.exponential(2, len(t)), np.minimum(o, c) - rng.exponential(2, len(t))
    q = dict(hours=(9.5, 15.5), brk=0.2, tol=0.5)
    full = carmine.signals(t, o, h, l, c, q)
    assert len(full) > 50, len(full)
    for i in sorted({x[0] for x in full})[::4]:
        k = i + 1
        assert [x for x in carmine.signals(t[:k], o[:k], h[:k], l[:k], c[:k], q) if x[0] == i] == [x for x in full if x[0] == i], i
    print(f"Carmine: {len(full)} сигнала, без поглед напред")


def test_books():
    """Стратегиите от книжките и оценката на графиката също не гледат напред."""
    from . import books, rush
    rng = np.random.default_rng(5)
    t = np.arange(pd.Timestamp("2026-01-05", tz="UTC").timestamp(), pd.Timestamp("2026-02-14", tz="UTC").timestamp(), 300).astype(int)
    t = t[pd.to_datetime(t, unit="s").dayofweek < 5]
    c = 20000 + np.cumsum(rng.normal(0, 12, len(t)))
    o = np.r_[c[0], c[:-1]]
    a = np.c_[t, o, np.maximum(o, c) + rng.exponential(5, len(t)), np.minimum(o, c) - rng.exponential(5, len(t)), c, rng.uniform(1, 9, len(t))]
    get = lambda x: books.Book(rush.Index("NASDAQ", x), x[:, 5]).signals()
    full = get(a)
    assert {x[2] for x in full} == {"orb", "noise"} and len(full) > 20, len(full)
    for i in sorted({x[0] for x in full})[::3]:                     # входът е на отварянето на следващата свещ, затова тя е в данните
        assert [x for x in get(a[:i + 2]) if x[0] == i] == [x for x in full if x[0] == i], i
    print(f"книжки: {len(full)} сигнала, без поглед напред")


def test_months():
    """Месецът се сменя в полунощ българско време, а пропуснатите месеци се смятат назад от сделките."""
    from .months import by_trades, mark
    s = dict(equity=997.17)
    mark(s, pd.Timestamp("2026-12-31 21:59", tz="UTC"))
    s["equity"] = 1010.0
    mark(s, pd.Timestamp("2026-12-31 22:01", tz="UTC"))
    assert s["months"] == {"2026-12": 997.17, "2027-01": 1010.0}, s
    t = [dict(exit_t=pd.Timestamp(d, tz="UTC").timestamp(), pnl=p) for d, p in (("2026-10-05", 5.0), ("2026-12-02", -2.0), ("2027-01-02", 1.0))]
    got = by_trades(t, 104.0, 104.5, pd.Timestamp("2027-01-03", tz="UTC").timestamp(), {"2026-09": 99.0})
    assert got == {"2026-09": 99.0, "2026-10": 105.0, "2026-11": 105.0, "2026-12": 103.0, "2027-01": 104.5}, got


if __name__ == "__main__":
    for t in (test_profile, test_exits, test_stocks, test_lesson, test_lesson_bot, test_scalp, test_carmine, test_books, test_months, test_replay):
        print(t.__name__)
        r = t()
        if t is test_replay:
            entries = lambda q: {(x[0], x[1], x[3], x[4]) for x in q}
            assert entries(r[0]) == entries(r[1]), "входовете се разминават с бектеста"
            # живият бот ползва фиксиран разход, бектестът - измерен спред, затова стопът е на центове разлика
            assert len(r[0] & r[1]) >= 0.9 * len(r[1]), "изходите се разминават с бектеста"
    print("всички проверки минават")
