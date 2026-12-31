"""Колко риск иска целта „+100% на месец“ и какво прави той със сметката."""
import numpy as np
import pandas as pd

RISKS = (0.005, 0.01, 0.02, 0.05, 0.10, 0.20, 0.30, 0.50)


def months(tr: pd.DataFrame):
    """R на всяка сделка, групирано по месец на изхода; месеците без сделки също участват."""
    m = pd.to_datetime(tr.exit_t, utc=True).dt.tz_localize(None).dt.to_period("M")
    g = tr.assign(m=m).sort_values("exit_t").groupby("m").R.apply(list)
    return g.reindex(pd.period_range(g.index[0], g.index[-1], freq="M")).apply(lambda x: x if isinstance(x, list) else [])


def month_ret(rs, f):
    return float(np.prod([max(0.0, 1 + f * r) for r in rs]) - 1) if rs else 0.0


def table(tr, start=1000.0, paths=20000, seed=11):
    ms = months(tr)
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, len(ms), (paths, 12))
    lev = tr.stop_pct.median()
    rows = []
    for f in RISKS:
        r = np.array([month_ret(x, f) for x in ms])
        eq = start * np.cumprod(1 + r)
        peak = np.maximum.accumulate(np.r_[start, eq])[1:]
        p = np.cumprod(1 + r[pick], axis=1)
        rows.append(dict(risk=f, leverage=round(f / lev, 1), avg_month=round(float(r.mean()), 4), median_month=round(float(np.median(r)), 4),
                         best_month=round(float(r.max()), 4), worst_month=round(float(r.min()), 4),
                         doubled=int((r >= 1).sum()), months=len(r), end=round(float(eq[-1]), 2),
                         max_dd=round(float((eq / peak - 1).min()), 4),
                         p_half_12m=round(float((p.min(axis=1) <= 0.5).mean()), 4),
                         p_double_12m=round(float((p[:, -1] >= 2).mean()), 4)))
    return rows, ms
