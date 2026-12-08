"""Skeptic Agent: търси противоречия и грешни хипотези. Не вярва на нищо по подразбиране.

Проверки:
  1. Поглед в бъдещето (look-ahead): сигналът, сметнат върху съкратени данни, трябва да е същият.
  2. Статистика: t-stat, Deflated Sharpe Ratio (Bailey & López de Prado 2014) за броя пробвани варианти,
     блоков bootstrap p-value на out-of-sample доходността.
  3. Разходи: Sharpe преди/след разходи и колко пъти разходите могат да се увеличат до нулева печалба.
  4. Закъснение: работи ли със +1 час закъснение на изпълнението.
  5. In-sample -> out-of-sample деградация (преоптимизация).
  6. Концентрация: дали печалбата идва от 1 инструмент или 1 година.
  7. Брой сделки: твърде малко за извод.
  8. В реално време: противоречие между надеждните модули -> вето (в fusion.py).
"""
import math
from statistics import NormalDist

import numpy as np
import pandas as pd

N = NormalDist()


def lookahead_check(fn, df, ctx, params, cuts=8, seed=1):
    """Сигналът (и стопът) на бар t, сметнат върху данни само до t, трябва да е същият като върху всички данни."""
    from .streams import raw_signature
    fe, fs = raw_signature(fn(df, ctx, **params))
    rng = np.random.default_rng(seed)
    lo = max(400, len(df) // 3)
    idx = sorted(rng.integers(lo, len(df) - 1, size=cuts))
    bad = 0
    for c in idx:
        t_end = df.index[c - 1]
        c2 = dict(ctx)
        c2["other"] = {k: v[v.index <= t_end] for k, v in ctx.get("other", {}).items()}
        pe, ps = raw_signature(fn(df.iloc[:c], c2, **params))
        if pe[-1] != fe[c - 1] or abs(ps[-1] - fs[c - 1]) > 1e-9 * max(1.0, abs(fs[c - 1])):
            bad += 1
    return {"checked": len(idx), "mismatch": bad, "ok": bad == 0}


def live_parity(fn, params, h1all, sym, tf, macro, cotd, cal, cuts=5, window=26000, seed=3):
    """Цялата верига както в paper.py: H1 история САМО до момента t (последните `window` бара) ->
    свещи H4/D1 -> модул -> позиция. Решението на ПОСЛЕДНИЯ бар трябва да е същото като решението
    на бектеста за същия бар (с всички данни). Ловува грешки, които lookahead_check не вижда:
    недовършени свещи, преобразуване на интервалите, логиката на стоп/цел в края на данните."""
    from . import data as D
    from . import streams as ST
    full_tf = {o: D.resample(h, tf) for o, h in h1all.items()}
    cx = {"sym": sym, "tf": tf, "macro": macro, "cot": cotd, "calendar": cal,
          "other": {o: v for o, v in full_tf.items() if o != sym}}
    h1 = h1all[sym]
    full = np.sign(ST.compute(fn, params, full_tf[sym], cx, h1, tf)[0])
    rng = np.random.default_rng(seed)
    n = len(h1)
    lo = min(n - 2, window + 500)
    idx = sorted(set(rng.integers(lo, n - 1, size=cuts).tolist())) if n - 1 > lo else []
    bad, det = 0, []
    for c in idx:
        t_end = h1.index[c - 1]
        part = {o: h[(h.index <= t_end)].iloc[-window:] for o, h in h1all.items()}
        ptf = {o: D.resample(h, tf) for o, h in part.items()}
        c2 = dict(cx)
        c2["other"] = {o: v for o, v in ptf.items() if o != sym}
        live = np.sign(ST.compute(fn, params, ptf[sym], c2, part[sym], tf)[0])[-1]
        if live != full[c - 1]:
            bad += 1
            det.append([str(t_end)[:16], int(live), int(full[c - 1])])
    return {"checked": len(idx), "mismatch": bad, "examples": det[:3]}


def deflated_sharpe(daily, n_trials, sr_var_trials):
    """Вероятност истинският Sharpe да е > 0, след корекция за n_trials опита (дневни стойности)."""
    d = np.asarray(daily, dtype=float)
    d = d[~np.isnan(d)]
    T = len(d)
    if T < 30 or d.std() == 0:
        return None
    sr = d.mean() / d.std()
    sk = float(pd.Series(d).skew())
    ku = float(pd.Series(d).kurt()) + 3
    g = 0.5772156649
    n = max(n_trials, 2)
    sr0 = math.sqrt(max(sr_var_trials, 1e-12)) * ((1 - g) * N.inv_cdf(1 - 1 / n) + g * N.inv_cdf(1 - 1 / (n * math.e)))
    den = math.sqrt(max(1 - sk * sr + (ku - 1) / 4 * sr * sr, 1e-9))
    return round(N.cdf((sr - sr0) * math.sqrt(T - 1) / den), 3)


def bootstrap_p(daily, reps=1000, block=10, seed=3):
    """P(средната <= 0) по stationary/block bootstrap на дневните доходности."""
    d = np.asarray(daily, dtype=float)
    d = d[~np.isnan(d)]
    n = len(d)
    if n < 50:
        return None
    rng = np.random.default_rng(seed)
    nb = n // block + 1
    means = np.empty(reps)
    for r in range(reps):
        st = rng.integers(0, n - block, size=nb)
        s = np.concatenate([d[i:i + block] for i in st])[:n]
        means[r] = s.mean()
    return round(float((means <= 0).mean()), 3)


def verdict(m):
    """m: обобщени резултати за модул (виж research.py). Връща (оценка 0-100, статус, бележки)."""
    notes = []
    sev = 0
    is_, oos = m["is"], m["oos"]
    lp = m.get("live_parity") or {}
    if lp.get("checked"):
        rate = lp["mismatch"] / lp["checked"]
        if rate > 0.1:
            notes.append(("critical", f"ГРЕШКА: решението на живо (paper) се различава от бектеста в {lp['mismatch']} от {lp['checked']} проверки"))
            sev += 100
        elif lp["mismatch"]:
            notes.append(("medium", f"Решението на живо се различава от бектеста в {lp['mismatch']} от {lp['checked']} проверки (напр. гап при входа)"))
            sev += 10
    if not m["lookahead"]["ok"]:
        notes.append(("critical", f"ПОГЛЕД В БЪДЕЩЕТО: {m['lookahead']['mismatch']} от {m['lookahead']['checked']} проверки дават друг сигнал при съкратени данни"))
        sev += 100
    if oos["sharpe"] <= 0:
        notes.append(("high", f"Губи out-of-sample (Sharpe {oos['sharpe']:+.2f})" + (f", въпреки in-sample {is_['sharpe']:+.2f} - вероятна преоптимизация" if is_["sharpe"] > 0.3 else "")))
        sev += 40
    elif is_["sharpe"] > 0 and oos["sharpe"] < 0.5 * is_["sharpe"]:
        notes.append(("medium", f"Out-of-sample е под половината от in-sample ({oos['sharpe']:+.2f} срещу {is_['sharpe']:+.2f})"))
        sev += 15
    if oos["sharpe_gross"] > 0.2 and oos["sharpe"] <= 0:
        notes.append(("high", f"Има сигнал преди разходи (Sharpe {oos['sharpe_gross']:+.2f}), но разходите го изяждат"))
    be = m.get("breakeven_cost")
    if be is not None and 0 < be < 1.5 and oos["sharpe"] > 0:
        notes.append(("medium", f"Чуплив към разходите: при {be:.1f}x по-високи разходи печалбата изчезва"))
        sev += 15
    if m.get("delay_sharpe") is not None and oos["sharpe"] > 0 and m["delay_sharpe"] < 0.5 * oos["sharpe"]:
        notes.append(("medium", f"Зависи от скоростта: с 1 час закъснение Sharpe пада до {m['delay_sharpe']:+.2f}"))
        sev += 15
    if m.get("dsr") is not None and m["dsr"] < 0.95:
        notes.append(("medium" if m["dsr"] > 0.5 else "high",
                      f"Deflated Sharpe {m['dsr']:.2f} (< 0.95): след {m['n_trials']} пробвани варианта резултатът може да е случаен"))
        sev += 15 if m["dsr"] > 0.5 else 25
    if m.get("boot_p") is not None and m["boot_p"] > 0.05 and oos["sharpe"] > 0:
        notes.append(("medium", f"Bootstrap p = {m['boot_p']:.2f}: печалбата out-of-sample не е статистически значима"))
        sev += 10
    if oos.get("trades", 0) < 100:
        notes.append(("medium", f"Само {oos.get('trades', 0)} сделки out-of-sample - твърде малко за извод"))
        sev += 10
    if m.get("top_sym_share") and m["top_sym_share"] > 0.6 and oos["sharpe"] > 0:
        notes.append(("medium", f"{int(m['top_sym_share'] * 100)}% от печалбата идва от {m['top_sym']}"))
        sev += 10
    npct = m.get("null_pct")
    if npct is not None and oos["sharpe_gross"] > 0 and npct < 0.95:
        notes.append(("medium", f"Сигналът преди разходи (Sharpe {oos['sharpe_gross']:+.2f}) не е по-добър от 95% от случайните "
                                f"стратегии (по-добър е от {npct * 100:.0f}%)"))
        sev += 10
    pc = m.get("paper_consistency")
    if pc is not None and pc < 0.98:
        notes.append(("medium", f"Paper сигналът (последните ~3 години история) съвпада с бектеста само в {pc * 100:.0f}% от часовете - зависи от началото на данните"))
        sev += 10
    rs = m.get("regime_stable")
    if rs is not None and oos["sharpe"] > 0 and rs < 2:
        notes.append(("medium", f"Печели стабилно (и in-sample, и out-of-sample) само в {rs} от 4 режима"))
        sev += 5
    if m.get("top_year_share") and m["top_year_share"] > 0.6 and oos["sharpe"] > 0:
        notes.append(("medium", f"{int(m['top_year_share'] * 100)}% от печалбата е от {m['top_year']} г."))
        sev += 10
    score = max(0, min(100, int(50 + 40 * oos["sharpe"] - sev * 0.6)))
    if sev >= 100:
        status = "ОТХВЪРЛЕН (грешка)"
    elif oos["sharpe"] <= 0:
        status = "ОТХВЪРЛЕН"
    elif sev >= 30:
        status = "СЪМНИТЕЛЕН"
    else:
        status = "ПРЕМИНАВА"
    return score, status, notes
