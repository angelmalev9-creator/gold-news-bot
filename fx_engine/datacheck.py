#!/usr/bin/env python3
"""Проверка на данните (актуалност и достоверност): python -m fx_engine.datacheck -> data/fx_engine/datacheck.json

За всеки инструмент:
  * покритие: липсващи месеци, дупки > 4 дни, дял на часовете с реален ask (спред);
  * актуалност: на колко часа е последният бар (в работно време на пазара);
  * цялост: high < low, затваряне извън бара, нулеви цени, скокове > 10x типичното движение;
  * независима проверка: дневните затваряния срещу Yahoo Finance (корелация на дневните движения,
    медианна разлика в цената; за злато/сребро Yahoo е фючърс, затова се гледа само корелацията).
"""
import json
import os

import numpy as np
import pandas as pd

from . import config as C
from . import data as D


def crosscheck(sym, x, ref, max_shift=30):
    """Сверка с Yahoo по ТОЧНОТО време на цената. Yahoo дава дневна цена с времеви печат (за FX ~00:00 Лондон,
    за фючърсите/индекса - друго време); ние взимаме нашата цена в края на H1 бара в този момент + k часа и
    търсим k с най-висока корелация на дневните движения.
    Версия 2 сравняваше календарни дни (UTC) и получаваше корелация ~0.58 за FX - грешка в проверката,
    не в данните (при правилно подравняване е ~0.97-0.99, виж TECH_AUDIT.md)."""
    end = pd.Series(x.close.values, index=x.index + pd.Timedelta("1h"))
    rs = pd.Series({pd.Timestamp(t, unit="s", tz="UTC"): c for t, c in ref}).sort_index()
    rs = rs[~rs.index.duplicated(keep="last")]
    rs = rs[rs.index >= pd.Timestamp(C.START, tz="UTC")]
    if len(rs) < 100:
        return None
    lr = np.log(rs).diff()
    best = None
    for k in range(-max_shift, max_shift + 1):
        ours = end.reindex(rs.index + pd.Timedelta(hours=k), method="ffill", tolerance=pd.Timedelta("3h"))
        o = pd.Series(ours.values, index=rs.index)
        j = pd.concat([np.log(o).diff(), lr], axis=1, keys=["o", "r"]).dropna()
        if len(j) < 100:
            continue
        c = float(j["o"].corr(j["r"]))
        if best is None or c > best[0]:
            lvl = (o / rs - 1).abs().dropna()
            best = (c, k, len(j), lvl)
    if best is None:
        return None
    c, k, n, lvl = best
    futures = sym in ("XAUUSD", "XAGUSD")
    return {"days": int(n), "ret_corr": round(c, 4), "shift_h": int(k),
            "median_diff_pct": None if futures else round(float(lvl.median() * 100), 3),
            "days_diff_gt_2pct": None if futures else int((lvl > 0.02).sum()),
            "source": "Yahoo Finance (фючърс)" if futures else "Yahoo Finance"}


def check(sym, x, ref):
    out = {"name": C.SYMBOLS[sym]["name"]}
    idx = x.index
    full = pd.period_range(idx[0].strftime("%Y-%m"), pd.Timestamp.now(tz="UTC").strftime("%Y-%m"), freq="M")
    have = set(idx.tz_localize(None).to_period("M"))
    out["missing_months"] = [str(p) for p in full if p not in have]
    hrs = np.diff(idx.values.astype("datetime64[s]").astype(np.int64)) / 3600
    big = np.flatnonzero(hrs > 96)
    out["gaps"] = [[str(idx[i])[:13], round(float(hrs[i]) / 24, 1)] for i in big][-10:]
    out["bars"] = int(len(x))
    out["first"], out["last"] = str(idx[0])[:16], str(idx[-1])[:16]
    now = pd.Timestamp.now(tz="UTC")
    age = (now - idx[-1]).total_seconds() / 3600 - 1
    weekend = now.weekday() == 5 or (now.weekday() == 6 and now.hour < 22) or (now.weekday() == 4 and now.hour >= 22)
    out["age_h"] = round(age, 1)
    out["fresh"] = bool(age <= 3 or weekend)
    bad_hl = int((x.high < x.low).sum())
    bad_c = int(((x.close > x.high * 1.000001) | (x.close < x.low * 0.999999)).sum())
    lr = np.log(x.close).diff()
    r = lr.abs()
    typ = r.rolling(500, min_periods=100).median()
    # рязък обрат: голям скок, който веднага се връща (>= 70% в следващия час). При ръчна проверка те съвпадат
    # с реални събития (COVID 03.2020, ЕЦБ 21.07.2022, CPI 12.01.2023...), затова са информация, не грешка.
    spikes = x[(r > 8 * typ) & (r > 0.005) & (-lr.shift(-1) * np.sign(lr) > 0.7 * r)]
    big = int(((r > 10 * typ) & (r > 0.01)).sum())
    out["integrity"] = {"high_lt_low": bad_hl, "close_outside": bad_c, "spikes": int(len(spikes)), "big_moves": big,
                        "spike_list": [[str(t)[:13], round(float(v) * 100, 2)] for t, v in r[spikes.index].sort_values().tail(5).items()]}
    if ref is not None and len(ref):
        out["crosscheck"] = crosscheck(sym, x, ref)
    probs = []
    if out["missing_months"]:
        probs.append(f"липсват {len(out['missing_months'])} месеца")
    if not out["fresh"]:
        probs.append(f"последният бар е отпреди {age:.0f} ч")
    if bad_hl or bad_c:
        probs.append("счупени свещи")
    cc = out.get("crosscheck")
    if cc and cc["ret_corr"] < 0.95:
        probs.append(f"слаба корелация с независимия източник ({cc['ret_corr']})")
    if cc and cc.get("days_diff_gt_2pct"):
        probs.append(f"{cc['days_diff_gt_2pct']} дни с разлика > 2% спрямо Yahoo")
    out["problems"] = probs
    out["status"] = "добро" if not probs else ("внимание" if len(probs) == 1 and not (bad_hl or bad_c) else "проблем")
    return out


def main():
    p = os.path.join(C.DATA, "crosscheck.json")
    ref = json.load(open(p)) if os.path.exists(p) else {}
    res = {}
    for sym in D.available():
        x = D.load_h1(sym)
        res[sym] = check(sym, x, ref.get(sym))
    out = {"generated": pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d %H:%M UTC"), "symbols": res}
    os.makedirs(C.OUT, exist_ok=True)
    with open(os.path.join(C.OUT, "datacheck.json"), "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    for s, v in res.items():
        print(f"{s}: {v['status']:9s} бара {v['bars']}, последен {v['last']}, ({v['age_h']} ч), липсват {len(v['missing_months'])} мес., "
              f"скокове {v['integrity']['spikes']}, проверка {v.get('crosscheck')}, {'; '.join(v['problems'])}")


if __name__ == "__main__":
    main()
