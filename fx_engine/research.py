#!/usr/bin/env python3
"""Пълното изследване (без LLM): python -m fx_engine.research

 1. Всеки модул x интервал x параметър x инструмент -> бектест с реалистични разходи на H1 решетка.
 2. Избор на параметъра САМО в in-sample (2016-2021), оценка out-of-sample (2022-днес).
 3. Skeptic Agent: look-ahead тест, Deflated Sharpe, bootstrap, разходи, закъснение, концентрация.
 4. Walk-forward на централния двигател (ретрениране на 6 месеца, прозорец 3 години) срещу:
    всеки модул сам, равни тегла, "най-добрият модул от миналото" и купи-и-дръж.
 5. Модел за paper търговията (последните 3 години) -> data/fx_engine/model.json
Резултат: data/fx_engine/report.json (чете се от таблото).
"""
import json
import os
import time

import numpy as np
import pandas as pd

from . import backtest as bt
from . import config as C
from . import data as D
from . import fusion as F
from . import regime as R
from . import skeptic as S
from . import streams as ST
from . import versions as V
from .modules import METHOD, MODULES, pkey

T0 = time.time()
PAPER_BARS = 26000      # толкова H1 бара ползва paper стъпката (виж paper.py)
ACCOUNT = 10000.0       # виртуален баланс в долари (за таблото)
LIVE_CUTS = int(os.environ.get("FX_LIVE_CUTS", "6"))   # проверки "paper = бектест" на модул и инструмент
VERSION = os.environ.get("FX_VERSION", "v3")


def _git_sha():
    try:
        import subprocess
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=C.ROOT).stdout.strip() or None
    except Exception:
        return None


def log(*a):
    print(f"[{time.time() - T0:7.1f}s]", *a, flush=True)


def daily_frame(idx, res, reg):
    day = D.session_day(idx)
    pos = np.sign(res["pos"])
    starts = np.r_[pos[0] != 0, (np.diff(pos) != 0) & (pos[1:] != 0)]
    if res.get("new") is not None:
        starts = starts | res["new"]
    starts = starts.astype(float)
    cols = {"pnl": res["pnl"], "gross": res["gross"], "cost": res["cost"], "ntr": starts}
    for r in range(4):
        cols[f"r{r}"] = np.where(reg == r, res["pnl"], 0.0)
    return pd.DataFrame(cols, index=idx).groupby(day).sum().astype(np.float32)


def pool(frames):
    """Средно за инструментите (всеки 1/N от капитала) по общия календар от дни."""
    df = pd.concat(frames, axis=1, keys=range(len(frames)), sort=True).fillna(0.0)
    return df.T.groupby(level=1).mean().T


def sr(x):
    return F._sr(x)


def dstats(d, ntr=None):
    d = d.astype(float)
    if len(d) < 20:
        return {"sharpe": 0, "ret_pa": 0, "maxdd": 0, "tstat": 0, "days": int(len(d))}
    yrs = max((d.index[-1] - d.index[0]).days / 365.25, 1e-9)
    eq = d.cumsum().values
    return {"sharpe": round(sr(d), 3), "ret_pa": round(float(d.sum() / yrs), 4), "vol_pa": round(float(d.std() * np.sqrt(252)), 4),
            "maxdd": round(float((np.maximum.accumulate(np.r_[0, eq])[1:] - eq).max()), 4),
            "tstat": round(F._t(d), 2), "days": int(len(d)), **({"trades": int(ntr)} if ntr is not None else {})}


def curve(d, step="W"):
    c = d.astype(float).cumsum().resample(step).last().ffill()
    return [[str(i.date()), round(float(v), 4)] for i, v in c.items()]


def main():
    os.makedirs(C.OUT, exist_ok=True)
    h1 = D.load_all()
    syms = list(h1)
    log("инструменти:", {s: len(v) for s, v in h1.items()})
    macro, cotd, cal = D.load_macro(), D.load_cot(), D.load_calendar()
    log("макро:", [k for k, v in macro.items() if v is not None], "COT:", list(cotd), "новини:", len(cal))
    tfd = {s: {tf: D.resample(h1[s], tf) for tf in C.TIMEFRAMES} for s in syms}
    reg = {s: R.classify(h1[s]) for s in syms}
    vols = {s: bt.vol_ann(h1[s]) for s in syms}
    is_end = pd.Timestamp(C.IS_END, tz="UTC")

    def ctx(sym, tf):
        return {"sym": sym, "tf": tf, "macro": macro, "cot": cotd, "calendar": cal,
                "other": {o: tfd[o][tf] for o in syms if o != sym}}

    # ------------------------------------------------ 1. всички потоци
    per_sym, tgts, smet = {}, {s: {} for s in syms}, {}
    for m, (fn, fam, tfs, grid) in MODULES.items():
        for tf in tfs:
            for p in grid:
                pk = pkey(p)
                key = (m, tf, pk)
                per_sym[key] = {}
                for sym in syms:
                    df = tfd[sym][tf]
                    tg, pos_x, xpx, new = ST.compute(fn, p, df, ctx(sym, tf), h1[sym], tf)
                    res = bt.run(h1[sym], pos_x, sym, delay=0, vol=vols[sym], exit_px=xpx, new=new)
                    idx = h1[sym].index
                    smet[(m, tf, pk, sym)] = {"is": bt.metrics(idx, res, idx < is_end), "oos": bt.metrics(idx, res, idx >= is_end)}
                    per_sym[key][sym] = daily_frame(idx, res, reg[sym])
                    tgts[sym][key] = np.sign(tg).astype(np.int8)
            log("модул", m, tfs)
    pooled = {k: pool(list(v.values())) for k, v in per_sym.items()}
    n_trials = len(pooled)
    log("потоци:", len(smet), "комбинации:", n_trials)

    # ------------------------------------------------ нулево разпределение: 20 случайни стратегии
    # (колко голям Sharpe може да се получи по чиста случайност в същите данни и със същите разходи)
    null_g, null_n = [], []
    rfn = MODULES["random"][0]
    for seed in range(100, 120):
        fr = []
        for sym in syms:
            _, px_, _, _ = ST.compute(rfn, dict(n=12, seed=seed), h1[sym], ctx(sym, "H1"), h1[sym], "H1")
            fr.append(daily_frame(h1[sym].index, bt.run(h1[sym], px_, sym, delay=0, vol=vols[sym]), reg[sym]))
        pdf = pool(fr)
        pdf = pdf[pdf.index >= is_end]
        null_g.append(sr(pdf["gross"]))
        null_n.append(sr(pdf["pnl"]))
    null = {"gross_p95": round(float(np.percentile(null_g, 95)), 3), "gross_p50": round(float(np.median(null_g)), 3),
            "net_p95": round(float(np.percentile(null_n, 95)), 3), "net_p50": round(float(np.median(null_n)), 3),
            "gross": [round(x, 3) for x in null_g], "net": [round(x, 3) for x in null_n]}
    log("случайни (OOS бруто Sharpe): медиана", null["gross_p50"], "95-и перцентил", null["gross_p95"])

    # ------------------------------------------------ 2-3. модул по модул: IS избор, OOS, Skeptic
    sr_is_all = [pooled[k]["pnl"][pooled[k].index < is_end].astype(float) for k in pooled]
    sr_var = float(np.var([x.mean() / x.std() for x in sr_is_all if x.std() > 0]))
    modules_out, la_ok = [], {}
    for m, (fn, fam, tfs, grid) in MODULES.items():
        for tf in tfs:
            cands = [(sr(pooled[(m, tf, pkey(p))]["pnl"][lambda d: d.index < is_end]), pkey(p), p) for p in grid]
            cands.sort(key=lambda x: -x[0])
            _, pk, p = cands[0]
            d = pooled[(m, tf, pk)]
            dis, doos = d[d.index < is_end], d[d.index >= is_end]
            is_tr = sum(smet[(m, tf, pk, s)]["is"]["trades"] for s in syms if smet[(m, tf, pk, s)]["is"])
            oos_tr = sum(smet[(m, tf, pk, s)]["oos"]["trades"] for s in syms if smet[(m, tf, pk, s)]["oos"])
            is_m, oos_m = dstats(dis["pnl"], is_tr), dstats(doos["pnl"], oos_tr)
            is_m["sharpe_gross"], oos_m["sharpe_gross"] = round(sr(dis["gross"]), 3), round(sr(doos["gross"]), 3)
            wins = [smet[(m, tf, pk, s)]["oos"]["win"] for s in syms if smet[(m, tf, pk, s)]["oos"]]
            pfs = [smet[(m, tf, pk, s)]["oos"]["pf"] for s in syms if smet[(m, tf, pk, s)]["oos"] and smet[(m, tf, pk, s)]["oos"]["pf"]]
            oos_m["win"] = round(float(np.mean(wins)), 3) if wins else None
            oos_m["pf"] = round(float(np.median(pfs)), 2) if pfs else None
            cost = float(doos["cost"].sum())
            be = round(float(doos["gross"].sum() / cost), 2) if cost > 0 else None
            # закъснение +1 час
            dl = []
            for sym in syms:
                _, p2, x2, n2 = ST.compute(fn, p, tfd[sym][tf], ctx(sym, tf), h1[sym], tf, delay=2)
                r2 = bt.run(h1[sym], p2, sym, delay=0, vol=vols[sym], exit_px=x2, new=n2)
                dl.append(daily_frame(h1[sym].index, r2, reg[sym]))
            dd = pool(dl)
            delay_sr = round(sr(dd["pnl"][dd.index >= is_end]), 3)
            # look-ahead тест върху два инструмента
            la = {"checked": 0, "mismatch": 0, "ok": True}
            for sym in [s for s in ("EURUSD", "XAUUSD") if s in syms]:
                r_ = S.lookahead_check(fn, tfd[sym][tf], ctx(sym, tf), p, cuts=6)
                la = {"checked": la["checked"] + r_["checked"], "mismatch": la["mismatch"] + r_["mismatch"],
                      "ok": la["ok"] and r_["ok"]}
            la_ok[(m, tf)] = la["ok"]
            # съвпадение paper <-> бектест: paper смята само върху последните ~3 години история
            agree = []
            for sym in [s for s in ("EURUSD", "XAUUSD") if s in syms]:
                hh = h1[sym].iloc[-PAPER_BARS:]
                tf_short = {o: D.resample(h1[o].iloc[-PAPER_BARS:], tf) for o in syms}
                cx = {"sym": sym, "tf": tf, "macro": macro, "cot": cotd, "calendar": cal,
                      "other": {o: tf_short[o] for o in syms if o != sym}}
                tg_s = ST.compute(fn, p, tf_short[sym], cx, hh, tf)[0]
                full = tgts[sym][(m, tf, pk)]
                agree.append(float((np.sign(tg_s[-500:]) == full[-500:]).mean()))
            paper_cons = round(float(np.mean(agree)), 3) if agree else None
            # решението на ПОСЛЕДНИЯ бар при история само до момента (както paper) срещу бектеста
            lp = {"checked": 0, "mismatch": 0, "examples": []}
            for sym in [s for s in ("EURUSD", "XAUUSD") if s in syms]:
                r_ = S.live_parity(fn, p, h1, sym, tf, macro, cotd, cal, cuts=LIVE_CUTS, window=PAPER_BARS)
                lp = {"checked": lp["checked"] + r_["checked"], "mismatch": lp["mismatch"] + r_["mismatch"],
                      "examples": (lp["examples"] + r_["examples"])[:3]}
            if lp["checked"] and lp["mismatch"] / lp["checked"] > 0.1:
                la_ok[(m, tf)] = False                 # грешка в имплементацията -> не влиза в двигателя
            sym_oos = {s: smet[(m, tf, pk, s)]["oos"] for s in syms}
            pos_ret = {s: v["ret_pa"] for s, v in sym_oos.items() if v and v["ret_pa"] > 0}
            yr = doos["pnl"].groupby(doos.index.year).sum()
            pos_yr = yr[yr > 0]
            reg_stable = sum(1 for r in range(4) if sr(dis[f"r{r}"]) > 0 and sr(doos[f"r{r}"]) > 0)
            null_pct = round(float((np.array(null_g) < oos_m["sharpe_gross"]).mean()), 2)
            rec = {"module": m, "family": fam, "tf": tf, "param": pk, "doc": (fn.__doc__ or "").strip(),
                   "fidelity": METHOD.get(m, ("-", ""))[0], "fidelity_note": METHOD.get(m, ("-", ""))[1],
                   "paper_consistency": paper_cons, "live_parity": lp, "regime_stable": reg_stable, "null_pct": null_pct,
                   "is": is_m, "oos": oos_m, "breakeven_cost": be, "delay_sharpe": delay_sr, "lookahead": la,
                   "n_trials": n_trials, "dsr": S.deflated_sharpe(doos["pnl"].values, n_trials, sr_var),
                   "boot_p": S.bootstrap_p(doos["pnl"].values),
                   "params_tried": [{"param": c[1], "is_sharpe": round(c[0], 3),
                                     "oos_sharpe": round(sr(pooled[(m, tf, c[1])]["pnl"][lambda d: d.index >= is_end]), 3)} for c in cands],
                   "by_sym": {s: ({k: v[k] for k in ("sharpe", "ret_pa", "trades", "win", "pf", "maxdd")} if v else None) for s, v in sym_oos.items()},
                   "by_regime": {R.NAMES[r]: round(sr(doos[f"r{r}"]), 2) for r in range(4)},
                   "by_regime_is": {R.NAMES[r]: round(sr(dis[f"r{r}"]), 2) for r in range(4)},
                   "by_year": {int(y): round(sr(g), 2) for y, g in d["pnl"].groupby(d.index.year)},
                   "curve": curve(d["pnl"])}
            if pos_ret:
                ts = max(pos_ret, key=pos_ret.get)
                rec["top_sym"], rec["top_sym_share"] = ts, round(pos_ret[ts] / sum(pos_ret.values()), 2)
            if len(pos_yr):
                rec["top_year"], rec["top_year_share"] = int(pos_yr.idxmax()), round(float(pos_yr.max() / pos_yr.sum()), 2)
            score, status, notes = S.verdict(rec)
            rec.update({"score": score, "status": status, "notes": notes})
            modules_out.append(rec)
            log(f"{m:19s} {tf} {pk:28s} IS {is_m['sharpe']:+.2f}  OOS {oos_m['sharpe']:+.2f} (бруто {oos_m['sharpe_gross']:+.2f})  {status}")

    # ------------------------------------------------ 4. walk-forward
    last = max(h1[s].index[-1] for s in syms)
    refits = list(pd.date_range(pd.Timestamp(C.WF_START, tz="UTC"), last, freq=f"{C.WF_STEP_MONTHS}MS"))
    wf_t = {v: {s: np.zeros(len(h1[s])) for s in syms} for v in ("fused", "loose", "equal", "best")}
    history, conflicts = [], {s: 0 for s in syms}
    mod_wf = {}
    for i, r0 in enumerate(refits):
        r1 = refits[i + 1] if i + 1 < len(refits) else last + pd.Timedelta("1h")
        t0 = r0 - pd.DateOffset(years=C.WF_TRAIN_YEARS)
        model = F.fit(pooled, per_sym, la_ok, t0, r0)
        eq_model = F.fit(pooled, per_sym, la_ok, t0, r0, gate=False)
        loose_model = F.fit(pooled, per_sym, la_ok, t0, r0, t_min=F.T_MIN)
        best = max(eq_model["streams"], key=lambda s: s["sr"]) if eq_model["streams"] else None
        history.append({"refit": str(r0.date()), "train": f"{t0.date()} .. {r0.date()}",
                        "streams": [{k: s[k] for k in ("module", "tf", "param", "sr", "t", "breakeven", "w", "allowed")} for s in model["streams"]],
                        "rejected": model["rejected"], "best_single": f"{best['module']} {best['tf']}" if best else None,
                        "t_min": model["t_min"],
                        "loose_streams": [{k: s[k] for k in ("module", "tf", "param", "sr", "t")} for s in loose_model["streams"]]})
        for s in eq_model["streams"]:
            key = (s["module"], s["tf"], s["param"])
            dd = pooled[key]
            seg = dd[(dd.index >= r0) & (dd.index < r1)]["pnl"]
            mod_wf.setdefault((s["module"], s["tf"]), []).append(seg)
        for sym in syms:
            idx = h1[sym].index
            msk = (idx >= r0) & (idx < r1)
            if not msk.any():
                continue
            sl = {k: v[msk] for k, v in tgts[sym].items()}
            g = reg[sym][msk]
            out, e, cf, _ = F.combine(sl, g, model, sym, explain=True)
            wf_t["fused"][sym][msk] = out
            conflicts[sym] += int(cf.sum())
            wf_t["equal"][sym][msk] = F.combine(sl, g, eq_model, sym, gate=False)
            wf_t["loose"][sym][msk] = F.combine(sl, g, loose_model, sym)
            if best:
                wf_t["best"][sym][msk] = sl[(best["module"], best["tf"], best["param"])]
    log("walk-forward прозорци:", len(refits))
    wf_daily, wf_sym = {}, {}
    wf_start = pd.Timestamp(C.WF_START, tz="UTC")
    per_sym_cap = ACCOUNT / len(syms)
    sim_trades = []
    for v, tt in wf_t.items():
        frames = []
        for sym in syms:
            res = bt.run(h1[sym], tt[sym], sym, vol=vols[sym])
            idx = h1[sym].index
            frames.append(daily_frame(idx, res, reg[sym]))
            if v == "fused":
                wf_sym[sym] = {"wf": bt.metrics(idx, res, idx >= wf_start), "oos": bt.metrics(idx, res, idx >= is_end)}
            if v in ("fused", "loose"):
                o = h1[sym].open.values
                for s0, e0, dr, r in bt.trades(idx, res["pos"], res["pnl"]):
                    e1 = min(e0 + 1, len(idx) - 1)
                    sim_trades.append({"variant": v, "sym": sym, "dir": dr, "entry_t": str(idx[s0])[:16], "entry": round(float(o[s0]), 5),
                                       "exit_t": str(idx[e1])[:16], "exit": round(float(o[e1]), 5), "hours": int(e1 - s0),
                                       "ret": round(r, 5), "usd": round(r * per_sym_cap, 2), "regime": R.NAMES[reg[sym][max(s0 - 1, 0)]] if reg[sym][max(s0 - 1, 0)] >= 0 else "-"})
        wf_daily[v] = pool(frames)
    sim_trades.sort(key=lambda x: x["entry_t"])
    # устойчивост на обединения двигател: +1 час закъснение и двойни разходи
    robust = {}
    for v in ("fused", "loose"):
        fr_d, fr_c = [], []
        for sym in syms:
            fr_d.append(daily_frame(h1[sym].index, bt.run(h1[sym], wf_t[v][sym], sym, delay=2, vol=vols[sym]), reg[sym]))
            fr_c.append(daily_frame(h1[sym].index, bt.run(h1[sym], wf_t[v][sym], sym, cost_mult=2.0, vol=vols[sym]), reg[sym]))
        robust[v] = (round(sr(pool(fr_d)["pnl"][lambda d: d.index >= wf_start]), 3), round(sr(pool(fr_c)["pnl"][lambda d: d.index >= wf_start]), 3))
    # купи и дръж (оразмерено по волатилност, без търговски разходи, с финансиране)
    bh = []
    for sym in syms:
        x = h1[sym]
        o = x.open.values
        ret = np.r_[o[1:] / o[:-1] - 1, 0.0]
        ret[:-1][np.diff(x.index.values.astype("datetime64[s]").astype(np.int64)) / 3600.0 > 96] = 0.0
        size = np.minimum(C.TARGET_VOL / np.maximum(vols[sym], 1e-6), C.MAX_LEVER)
        size = np.r_[size[0], size[:-1]]
        dt = np.r_[np.diff(x.index.values.astype("datetime64[s]").astype(np.int64)) / 3600.0, 1.0]
        pnl = size * ret - size * bt.swap_pa(sym, x.index)[0] * dt / bt.HOURS_PA
        bh.append(pd.Series(pnl, index=x.index).groupby(D.session_day(x.index)).sum().to_frame("pnl"))
    wf_daily["buyhold"] = pool(bh)

    def wfstats(d):
        d = d[d.index >= wf_start]
        return {"wf": dstats(d["pnl"], int(d["ntr"].sum()) if "ntr" in d else None),
                "holdout": dstats(d["pnl"][d.index >= is_end], int(d["ntr"][d.index >= is_end].sum()) if "ntr" in d else None),
                "sharpe_gross": round(sr(d["gross"]), 3) if "gross" in d else None,
                "by_year": {int(y): round(float(g.sum()), 4) for y, g in d["pnl"].groupby(d.index.year)},
                "curve": curve(d["pnl"])}

    combined = {v: wfstats(d) for v, d in wf_daily.items()}
    combined["fused"]["by_regime"] = {R.NAMES[r]: round(sr(wf_daily["fused"][f"r{r}"][wf_daily["fused"].index >= wf_start]), 2) for r in range(4)}
    combined["fused"]["by_sym"] = wf_sym
    combined["fused"]["conflict_bars"] = conflicts
    combined["fused"]["dsr"] = S.deflated_sharpe(wf_daily["fused"]["pnl"][wf_daily["fused"].index >= wf_start].values, n_trials, sr_var)
    combined["fused"]["boot_p"] = S.bootstrap_p(wf_daily["fused"]["pnl"][wf_daily["fused"].index >= wf_start].values)
    for v in ("fused", "loose"):
        combined[v]["delay_sharpe"], combined[v]["cost2_sharpe"] = robust[v]
    combined["loose"]["dsr"] = S.deflated_sharpe(wf_daily["loose"]["pnl"][wf_daily["loose"].index >= wf_start].values, n_trials, sr_var)
    combined["loose"]["boot_p"] = S.bootstrap_p(wf_daily["loose"]["pnl"][wf_daily["loose"].index >= wf_start].values)
    # всеки 6-месечен прозорец = една симулация "на сляпо" (обучение само върху миналото)
    for i, h in enumerate(history):
        r0 = pd.Timestamp(h["refit"], tz="UTC")
        r1 = pd.Timestamp(history[i + 1]["refit"], tz="UTC") if i + 1 < len(history) else last + pd.Timedelta("1D")
        h["to"] = str(min(r1, last).date())
        for v, key in (("fused", ""), ("loose", "loose_")):
            fd = wf_daily[v]
            seg = fd[(fd.index >= r0) & (fd.index < r1)]
            h[key + "result"] = round(float(seg["pnl"].sum()), 4)
            h[key + "usd"] = round(float(seg["pnl"].sum()) * ACCOUNT, 2)
            h[key + "trades"] = int(seg["ntr"].sum())
    per_module_wf = []
    for (m, tf), segs in mod_wf.items():
        d = pd.concat(segs)
        d = d[~d.index.duplicated()]
        per_module_wf.append({"module": m, "tf": tf, "family": MODULES[m][1], **dstats(d)})
    per_module_wf.sort(key=lambda x: -x["sharpe"])
    log("обединен (строг скептик) WF Sharpe:", combined["fused"]["wf"]["sharpe"], "сделки", combined["fused"]["wf"].get("trades"),
        "| хлабав (v1):", combined["loose"]["wf"]["sharpe"], "holdout:", combined["fused"]["holdout"]["sharpe"],
        "| равни тегла:", combined["equal"]["wf"]["sharpe"], "| най-добрият от миналото:", combined["best"]["wf"]["sharpe"],
        "| купи-и-дръж:", combined["buyhold"]["wf"]["sharpe"])

    # ------------------------------------------------ корелации
    closes = pd.DataFrame({s: h1[s].close.groupby(D.session_day(h1[s].index)).last() for s in syms}).pct_change(fill_method=None)
    corr_i = closes[closes.index >= is_end].corr().round(2)
    top = sorted(modules_out, key=lambda r: -r["oos"]["sharpe"])[:12]
    mc = pd.DataFrame({f"{r['module']} {r['tf']}": pooled[(r["module"], r["tf"], r["param"])]["pnl"].astype(float) for r in top})
    corr_m = mc[mc.index >= is_end].fillna(0).corr().round(2)

    # ------------------------------------------------ 5. модел за paper
    model_now = F.fit(pooled, per_sym, la_ok, last - pd.DateOffset(years=C.WF_TRAIN_YEARS), last + pd.Timedelta("1h"))
    with open(os.path.join(C.OUT, "model.json"), "w") as f:
        json.dump(model_now, f, ensure_ascii=False, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))

    info = {}
    for s in syms:
        x = h1[s]
        info[s] = {"name": C.SYMBOLS[s]["name"], "from": str(x.index[0].date()), "to": str(x.index[-1]), "bars": len(x),
                   "spread_median": float(x.spread.median()), "spread_p90": float(x.spread.quantile(0.9)),
                   "extra": C.EXTRA[s], "gaps": int((np.diff(x.index.values.astype("datetime64[s]").astype(np.int64)) > 96 * 3600).sum()), "regime_now": R.NAMES[reg[s][-1]] if reg[s][-1] >= 0 else "-",
                   "regime_share": R.describe(x, reg[s])["share"]}
    report = {"generated": pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d %H:%M UTC"), "runtime_s": round(time.time() - T0),
              "periods": {"start": C.START, "is_end": C.IS_END, "wf_start": C.WF_START, "last": str(last)},
              "costs": {"financing_pa": C.FINANCING_PA, "swap_model": C.SWAP_MODEL, "swap_markup": C.SWAP_MARKUP,
                        "target_vol": C.TARGET_VOL, "delay_bars": 1, "extra": C.EXTRA, "min_spread": C.MIN_SPREAD},
              "version": VERSION, "criteria": V.CRITERIA.get(VERSION), "code": _git_sha(),
              "instruments": info, "modules": modules_out, "per_module_wf": per_module_wf, "combined": combined,
              "wf_history": history, "model_now": model_now, "n_trials": n_trials,
              "corr_instruments": {"cols": list(corr_i.columns), "rows": corr_i.values.tolist()},
              "corr_modules": {"cols": list(corr_m.columns), "rows": corr_m.values.tolist()},
              "news_events": len(cal), "account": ACCOUNT, "null": null, "sim_trades": sim_trades[-400:], "sim_trades_total": len(sim_trades),
              "module_curves_oos": {f"{r['module']} {r['tf']}": curve(pooled[(r["module"], r["tf"], r["param"])]["pnl"][lambda d: d.index >= is_end], "ME") for r in modules_out}}
    with open(os.path.join(C.OUT, "report.json"), "w") as f:
        json.dump(report, f, ensure_ascii=False, separators=(",", ":"), default=lambda o: o.item() if hasattr(o, "item") else str(o))
    if os.environ.get("FX_RECORD", "1") == "1":
        V.record(json.loads(json.dumps(report, default=lambda o: o.item() if hasattr(o, "item") else str(o))), VERSION)
    log("готово ->", os.path.join(C.OUT, "report.json"))


if __name__ == "__main__":
    main()
