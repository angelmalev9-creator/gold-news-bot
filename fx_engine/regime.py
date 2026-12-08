"""Regime Agent: разпознава пазарните условия за всеки H1 бар, само с минали данни.

  посока на движението: Kaufman efficiency ratio за 5 дни (120 H1 бара) спрямо медианата за последната
  година -> "тренд" или "диапазон";
  волатилност: ATR(24) спрямо медианата за последната година -> "бурен" (> 1.15x) или "спокоен".
"""
import numpy as np
import pandas as pd

from .indicators import atr, efficiency_ratio

NAMES = ["Тренд / спокоен", "Тренд / бурен", "Диапазон / спокоен", "Диапазон / бурен"]
WIN = 6000          # ~ 1 година H1 бара


def classify(h1):
    er = efficiency_ratio(h1.close, 120)
    er_med = er.rolling(WIN, min_periods=1000).median()
    a = atr(h1, 24)
    a_med = a.rolling(WIN, min_periods=1000).median()
    trend = (er > er_med).values
    hot = (a > 1.15 * a_med).values
    g = np.where(trend, np.where(hot, 1, 0), np.where(hot, 3, 2))
    g[np.isnan(er_med.values) | np.isnan(a_med.values)] = -1        # загряване: без режим
    return g.astype(np.int8)


def describe(h1, g):
    """Текущ режим + разпределение (за таблото)."""
    cur = int(g[-1])
    share = {NAMES[i]: round(float((g == i).mean()), 3) for i in range(4)}
    return {"current": NAMES[cur] if cur >= 0 else "няма данни", "share": share}
