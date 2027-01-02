"""Тестът, който сайтът показва за втората демо сметка (двоен връх / двойно дъно, 4 часа, от 1 до 4 сесии).

    python -m swing.lesson_report markets   -> 8 пазара от 2016 г. (данните са в хранилището)
    python -m swing.lesson_report stocks    -> фирмите за последните ~2 години (Yahoo; пуска се от Actions -> lesson-test)

Пише в data/swing/lesson_test.json. Контролата са същите сделки, отворени в случаен момент.
Фирмите са днешният списък от големи компании, затова резултатът за покупки е малко разкрасен.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

from .lesson_bot import DATA, NAME, NY, one, prepare, read, simulate
from .target import month_ret, months

OUT = os.path.join(DATA, "lesson_test.json")


def short(x):
    from .lesson_test import st
    r = st(x)
    r.update(ctl=round(float(x.ctl.mean()), 4), start=str(x.t.min().date()), end=str(x.t.max().date()))
    for k, m in (("buy", x.side > 0), ("sell", x.side < 0)):
        r[k] = st(x[m])
    return r


def markets():
    from fx_engine import config as C
    from . import lesson_test as T
    rng, out = np.random.default_rng(5), []
    for s in C.SYMBOLS:
        m = T.Market(s, "H4")
        sig = [x for x in T.signals(*[m.d[k].values for k in ("open", "high", "low", "close")]) if x[2] == NAME]
        tr = T.run(m, sig, 4, 1)
        tr["ctl"] = np.nanmean(T.control(m, tr, 4, rng, 30, 1), axis=1)
        out.append(tr)
    a = pd.concat(out, ignore_index=True)
    return dict(markets=short(a), goldndx=short(a[a.sym.isin(["XAUUSD", "NAS100"])]), since2022=short(a[a.t >= T.SPLIT]))


def stocks():
    from .market import Yahoo
    from .universe import STOCKS
    now, rng, rows, n = pd.Timestamp.now(tz="UTC"), np.random.default_rng(5), [], 0
    H = {}
    for i in range(0, len(STOCKS), 25):
        H.update(Yahoo().many(STOCKS[i:i + 25], "729d", "60m"))
    for sym, h in H.items():
        if len(h) < 1000:
            print("без данни", sym, len(h))
            continue
        n += 1
        h, b, days = prepare(h.tz_convert("UTC"), "stock", now)
        for x in simulate(h, b, days, "stock"):
            c = []
            for _ in range(200):
                j = int(rng.integers(400, len(h) - 40))
                o = float(h.open.iloc[j])
                r = one(h, days, j, x["side"], o * (1 - x["side"] * x["dist"]), o * (1 + x["side"] * x["aim"]), "stock")
                if r:
                    c.append(r["R"])
                if len(c) == 30:
                    break
            rows.append(dict(sym=sym, t=x["t"], exit_t=h.index[h.index.get_loc(x["t"]) + x["k"]], side=x["side"], R=x["R"], rr=x["rr"], hours=x["k"], why=x["why"], ctl=float(np.mean(c)) if c else np.nan))
    a = pd.DataFrame(rows)
    print(n, "фирми", len(a), "сделки", a.why.value_counts().to_dict())
    ms = [[str(m), round(month_ret(r, 0.01), 4)] for m, r in months(a).items()]       # риск 1% на сделка, всички сигнали
    return dict(stocks=dict(short(a), companies=n, months=ms))


if __name__ == "__main__":
    d = read(OUT, {})
    d.update(markets() if sys.argv[1] == "markets" else stocks())
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    print(json.dumps(d, ensure_ascii=False, indent=1))
