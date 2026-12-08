"""Изпълнение и разходи. Всички потоци се изпълняват на H1 решетка:

  - решение при затварянето на бар t -> сделка на ОТВАРЯНЕТО на бар t+delay (delay=1 по подразбиране);
  - купува се на ask (bid + реалния спред на Dukascopy в този час, но не по-малко от MIN_SPREAD),
    продава се на bid; отгоре: комисионна + приплъзване (config.EXTRA) за всяка страна;
  - финансиране/суап: FINANCING_PA годишно за времето в позиция (вкл. уикенди);
  - размер: при входа = TARGET_VOL / (годишна волатилност до момента), таван MAX_LEVER, и се пази
    до изхода (без постоянно преоразмеряване, което би трупало разходи).
"""
import numpy as np
import pandas as pd

from . import config as C

HOURS_PA = 365 * 24


def vol_ann(h1):
    r = np.log(h1.close).diff()
    v = r.ewm(span=24 * 20, min_periods=24 * 5).std() * np.sqrt(252 * 24)
    return v.bfill().values


def run(h1, target, sym, delay=1, cost_mult=1.0, vol=None, exit_px=None, new=None):
    """target: масив (-1..1) на H1 решетката, решен при затварянето на бара.
    Връща dict с масиви на бар: pos (позиция с размер), pnl (нето), gross, cost."""
    n = len(h1)
    tgt = np.nan_to_num(np.asarray(target, dtype=float))
    if vol is None:
        vol = vol_ann(h1)
    ex = np.zeros(n)
    ex[delay:] = tgt[:n - delay] if delay else tgt
    vol_d = np.empty(n)
    vol_d[:] = np.nan
    lag = max(delay, 1)                           # размерът се решава с волатилността ПРЕДИ входа
    vol_d[lag:] = vol[:n - lag]
    # размер: фиксиран при всяка промяна на посоката
    chg = np.r_[True, np.diff(ex) != 0]
    again = np.zeros(n, bool)
    if new is not None:                           # нова сделка в същата посока веднага след изход
        again = new & ~chg
        chg = chg | new
    size = np.where(chg & (ex != 0), np.minimum(C.TARGET_VOL / np.maximum(vol_d, 1e-6), C.MAX_LEVER), np.nan)
    size = pd.Series(size).ffill().fillna(0).values
    pos = ex * size
    o = h1.open.values
    ret = np.zeros(n)
    ret[:-1] = o[1:] / o[:-1] - 1                 # от отварянето на бара до отварянето на следващия
    hrs = np.diff(h1.index.values.astype("datetime64[s]").astype(np.int64)) / 3600.0
    ret[:-1][hrs > 96] = 0.0                      # дупка в данните (> 4 дни): не броим скока като печалба/загуба
    if exit_px is not None:                       # изход вътре в бара по стоп/цел
        m = ~np.isnan(exit_px)
        ret[m] = exit_px[m] / o[m] - 1
    gross = pos * ret
    trade = np.abs(np.diff(np.r_[0.0, pos]))
    if again.any():                               # изход + нов вход: плащаме и двете страни
        prev = np.r_[0.0, pos[:-1]]
        trade[again] = np.abs(prev[again]) + np.abs(pos[again])
    unit_cost = (h1.spread.values / 2 + C.EXTRA[sym]) / o
    cost = trade * unit_cost * cost_mult
    dt = np.r_[np.diff(h1.index.values.astype("datetime64[s]").astype(np.int64)) / 3600.0, 1.0]
    fin = np.abs(pos) * C.FINANCING_PA * dt / HOURS_PA
    pnl = gross - cost - fin
    return {"pos": pos, "pnl": pnl, "gross": gross, "cost": cost + fin, "new": again}


def trades(h1, pos, pnl, again=None):
    """Списък сделки: (вход, изход, посока, нето доходност)."""
    p = np.sign(pos)
    out = []
    i, n = 0, len(p)
    st = np.r_[p[0] != 0, (np.diff(p) != 0) & (p[1:] != 0)]
    if again is not None:
        st = st | again
    starts = np.flatnonzero(st)
    for s in starts:
        e = s
        while e + 1 < n and p[e + 1] == p[s] and not st[e + 1]:
            e += 1
        out.append((s, e, int(p[s]), float(pnl[s:e + 1].sum())))
    return out


def daily(index, pnl):
    s = pd.Series(pnl, index=index)
    d = s.groupby(s.index.floor("1D")).sum()
    return d


def metrics(index, res, mask=None, with_trades=True):
    pnl, gross, cost, pos = res["pnl"], res["gross"], res["cost"], res["pos"]
    again = res.get("new")
    if mask is not None:
        idx = index[mask]
        pnl, gross, cost, pos = pnl[mask], gross[mask], cost[mask], pos[mask]
        again = again[mask] if again is not None else None
    else:
        idx = index
    if len(pnl) == 0:
        return None
    d = daily(idx, pnl)
    years = max((idx[-1] - idx[0]).days / 365.25, 1e-9)
    sd = d.std()
    sr = float(d.mean() / sd * np.sqrt(252)) if sd > 0 else 0.0
    dg = daily(idx, gross)
    sr_g = float(dg.mean() / dg.std() * np.sqrt(252)) if dg.std() > 0 else 0.0
    eq = np.cumsum(pnl)
    dd = float((np.maximum.accumulate(np.r_[0, eq])[1:] - eq).max()) if len(eq) else 0.0
    out = {"sharpe": round(sr, 3), "sharpe_gross": round(sr_g, 3), "ret_pa": round(float(pnl.sum() / years), 4),
           "vol_pa": round(float(sd * np.sqrt(252)), 4), "maxdd": round(dd, 4), "exposure": round(float((pos != 0).mean()), 3),
           "cost_pa": round(float(cost.sum() / years), 4), "gross_pa": round(float(gross.sum() / years), 4),
           "tstat": round(float(d.mean() / sd * np.sqrt(len(d))) if sd > 0 else 0.0, 2), "days": int(len(d))}
    if with_trades:
        tr = trades(idx, pos, pnl, again)
        r = np.array([t[3] for t in tr]) if tr else np.zeros(0)
        out.update({"trades": len(tr), "trades_pa": round(len(tr) / years, 1),
                    "win": round(float((r > 0).mean()), 3) if len(r) else 0.0,
                    "pf": round(float(r[r > 0].sum() / -r[r < 0].sum()), 2) if (r < 0).any() else None,
                    "avg_bps": round(float(r.mean() * 1e4), 2) if len(r) else 0.0})
    return out
