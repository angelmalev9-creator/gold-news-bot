"""Превръща изхода на модул в позиция на H1 решетката.

Модулите връщат едно от двете:
  * масив позиции (-1/0/+1) на своя интервал - "позиционни" модули (тренд, моментум, ...);
  * dict "сделки" с вход + стоп + цел (+ изходни условия, таван на бара) - както търгуват практиците
    (price action, подкрепа/съпротива, пробиви, ликвидност, обем). Стопът и целта се проверяват
    ВЪТРЕ в H1 бара по high/low; ако в един бар са ударени и двете, приемаме стопа (по-лошия случай).

compute() връща (tgt, pos, exit_px, new):
  tgt     - решението при затварянето на всеки H1 бар (за централния двигател и paper);
  pos     - изпълнената позиция (вход на отварянето на бара след решението + delay-1);
  exit_px - цена на изход вътре в бара (стоп/цел), иначе NaN;
  new     - начало на нова сделка (или None за позиционните модули).
"""
import numpy as np
import pandas as pd

from . import data as D


def events_to_h1(arr, tf, tf_index, h1_index, t_last=None):
    """Събитие на бар от интервал tf -> H1 барът, при чието затваряне то е известно (без ffill)."""
    out = np.full(len(h1_index), np.nan)
    a = np.asarray(arr, dtype=float)
    nz = np.flatnonzero(~np.isnan(a) & (a != 0)) if a.dtype.kind == "f" else np.flatnonzero(a)
    if not len(nz):
        return out
    t = D.last_h1(tf_index, tf, t_last)[nz]
    pos = np.searchsorted(h1_index.values, t.values, side="left")
    ok = pos < len(h1_index)
    out[pos[ok]] = a[nz[ok]]
    return out


def _level_to_h1(arr, tf, tf_index, h1_index, entry_mask, t_last=None):
    out = np.full(len(h1_index), np.nan)
    a = np.asarray(arr, dtype=float)
    idx = np.flatnonzero(entry_mask)
    if not len(idx):
        return out
    t = D.last_h1(tf_index, tf, t_last)[idx]
    pos = np.searchsorted(h1_index.values, t.values, side="left")
    ok = pos < len(h1_index)
    out[pos[ok]] = a[idx[ok]]
    return out


def trade_sim(h1, entry, stop, target, max_h1, exit_long, exit_short, delay=1):
    """entry/stop/target: на H1 решетката, на бара на решението. Изпълнение: вход на open[i+delay].
    Цените на графиката са bid. Дълга позиция излиза на bid (стоп/цел се сравняват с bid high/low).
    Къса позиция излиза с покупка на ask = bid + спред: стопът ѝ се удря, когато ASK стигне нивото, и
    целта - когато ask слезе до нея (версия 2 сравняваше с bid -> късите стопове закъсняваха, а целите
    се изпълняваха един спред по-рано - леко оптимистично). Върнатата цена на изход е в bid термини;
    половин спред + EXTRA на страна се начисляват отделно в backtest.run, така че нетният резултат е
    точно цената на изпълнение."""
    n = len(h1)
    o, hi, lo = h1.open.values, h1.high.values, h1.low.values
    sp = h1.spread.values if "spread" in h1 else np.zeros(n)
    pos = np.zeros(n)
    xpx = np.full(n, np.nan)
    new = np.zeros(n, bool)          # начало на нова сделка (за разходите при вход веднага след изход)
    tail = 0.0                       # желаната позиция СЛЕД последния бар (за paper: решението "сега")
    i = 0
    starts = np.flatnonzero(~np.isnan(entry) & (entry != 0))
    k = 0
    while k < len(starts):
        d0 = starts[k]
        j0 = d0 + delay
        if j0 >= n:
            if j0 >= i:                 # сигнал за вход на последния бар -> влизаме на следващото отваряне
                tail = float(np.sign(entry[d0]))
            break
        if j0 < i:                      # още сме в предишна сделка
            k += 1
            continue
        dr = float(np.sign(entry[d0]))
        st, tg = stop[d0], target[d0]
        # за къса позиция нивата се сравняват с ask (= bid + спред на бара)
        adj = 0.0 if dr > 0 else 1.0
        ep = o[j0] + adj * sp[j0]
        if not np.isnan(st) and (ep - st) * dr <= 0:   # цената вече е отвъд стопа при входа (гап)
            k += 1
            continue
        hard_end = j0 + int(max_h1) - 1 if max_h1 else None     # таван на продължителността (бара)
        j = j0
        new[j0] = True
        while True:
            pos[j] = dr
            a = adj * sp[j]
            oj, hj, lj = o[j] + a, hi[j] + a, lo[j] + a          # bid за дълга, ask за къса
            if not np.isnan(st):
                if (oj - st) * dr <= 0 and j > j0:              # гап през стопа -> на отварянето
                    xpx[j] = o[j]
                    break
                if (lj <= st) if dr > 0 else (hj >= st):
                    xpx[j] = st - a
                    break
            if not np.isnan(tg):
                if (hj >= tg) if dr > 0 else (lj <= tg):
                    xpx[j] = (max(tg, oj) if dr > 0 else min(tg, oj)) - a
                    break
            ex = exit_long if dr > 0 else exit_short
            if (hard_end is not None and j >= hard_end) or (ex is not None and ex[j]):
                break                   # изход при затварянето -> на следващото отваряне
            if j >= n - 1:              # краят на данните, сделката е още отворена (версия 2: броеше се за изход)
                tail = dr
                break
            j += 1
        i = j + 1
        k += 1
    return pos, xpx, new, tail


def compute(fn, params, df, ctx, h1, tf, delay=1):
    out = fn(df, ctx, **params)
    tl = df["t_last"].values if (tf != "H1" and "t_last" in df) else None
    if isinstance(out, dict):
        ent = np.asarray(out["entry"], dtype=float)
        mask = ~np.isnan(ent) & (ent != 0)
        e_h1 = events_to_h1(ent, tf, df.index, h1.index, tl)
        s_h1 = _level_to_h1(out.get("stop", np.full(len(df), np.nan)), tf, df.index, h1.index, mask, tl)
        t_h1 = _level_to_h1(out.get("target", np.full(len(df), np.nan)), tf, df.index, h1.index, mask, tl)
        mult = int(D.tf_delta(tf) / pd.Timedelta("1h"))
        max_h1 = out.get("max_bars", 0) * mult
        xl = out.get("exit_long")
        xs = out.get("exit_short")
        xl = D.to_h1(pd.Series(np.asarray(xl, float), index=df.index), tf, h1.index, tl).values > 0 if xl is not None else None
        xs = D.to_h1(pd.Series(np.asarray(xs, float), index=df.index), tf, h1.index, tl).values > 0 if xs is not None else None
        pos, xpx, new, tail = trade_sim(h1, e_h1, s_h1, t_h1, max_h1, xl, xs, delay=delay)
        # решение при затварянето на бар k = позицията на бар k+delay
        tgt = np.zeros(len(h1))
        tgt[:len(h1) - delay] = pos[delay:]
        # последните delay бара нямат "следващ" бар в данните: решението е състоянието на сделката в края.
        # Версия 2 оставяше 0 -> на живо (paper) всеки модул със стоп/цел винаги "гласуваше" 0, дори в позиция.
        tgt[len(h1) - delay:] = tail
        # (изходът по стоп/цел вътре в бар j НЕ се знае при затварянето на j-1, затова tgt[j-1] остава в позиция)
        return tgt, pos, xpx, new
    sig = np.asarray(out, dtype=float)
    tgt = D.to_h1(pd.Series(sig, index=df.index), tf, h1.index, tl).values
    pos = np.zeros(len(h1))
    pos[delay:] = tgt[:len(h1) - delay]
    return tgt, pos, np.full(len(h1), np.nan), None


def raw_signature(out):
    """За look-ahead теста: последната стойност на изхода на модула."""
    if isinstance(out, dict):
        e = np.nan_to_num(np.asarray(out["entry"], float))
        s = np.nan_to_num(np.asarray(out.get("stop", np.zeros(len(e))), float))
        return e, s
    a = np.nan_to_num(np.asarray(out, float))
    return a, a
