#!/usr/bin/env python3
"""Пакет данни за уеб платформата (Vercel) и за Supabase:  python -m fx_engine.export_web

Чете само готовите резултати и пише data/fx_engine/web/:
  bundle.json   - всичко за таблото: изследване, PAPER, forward test, агенти, данни, тестове, версии,
                  макро, календар, източници, разходи
  bars_h1.json  - последните 30 дни часови свещи (за интерактивните графики)
  bars_d1.json  - дневни свещи (търговски сесии) от 2016 г.
Файловете се качват в GitHub на всеки час; Supabase ги изтегля (edge function fx-sync) и пази историята,
а сайтът във Vercel чете от Supabase (с резервен вариант директно от GitHub). Без LLM, без брокер.
"""
import json
import os

import pandas as pd

from . import config as C
from . import data as D

WEB = os.path.join(C.OUT, "web")
HERE = os.path.dirname(__file__)


def _load(p, d=None):
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            try:
                return json.load(f)
            except ValueError:
                return d
    return d


def _save(name, obj):
    p = os.path.join(WEB, name)
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    if os.path.exists(p) and open(p, encoding="utf-8").read() == s:
        return False
    with open(p, "w", encoding="utf-8") as f:
        f.write(s)
    return True


def _slim_report(rep):
    rep = dict(rep)
    mods = []
    for m in rep.get("modules", []):
        m = dict(m)
        c = m.get("curve") or []
        m["curve"] = c[::4] + (c[-1:] if c and (len(c) - 1) % 4 else [])
        mods.append(m)
    rep["modules"] = mods
    rep["sim_trades"] = (rep.get("sim_trades") or [])[-300:]
    return rep


def _macro():
    raw = _load(os.path.join(C.DATA, "macro.json"), {}) or {}
    cut = str((pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=3 * 365)).date())
    out = {}
    for k, rows in raw.items():
        if not rows:
            continue
        r = [x for x in rows if x[0] >= cut]
        before = [x for x in rows if x[0] < cut]
        if before:                                        # стойността в началото на прозореца (редки серии като лихви)
            r = [[cut, before[-1][1]]] + r
        if len(r) > 160:                                  # дневните серии -> седмично (за графиката стига)
            step = len(r) / 160
            r = [r[int(i * step)] for i in range(160)] + [r[-1]]
        out[k] = {"last": rows[-1], "hist": r}
    return out


def _forward_hourly(rows, summ, maxpts=600):
    """Натрупаният резултат на портфейла по часове (от лога на forward теста). Началото е стойността
    преди най-ранния ред в лога, така че краят съвпада с общия резултат."""
    out = {}
    for x in summ:
        src = x["source"]
        rr = [r for r in rows if src in (r.get("port") or {})]
        pts = [(max((i["t1"] for i in r.get("items", [])), default=r["t_eval"]), r["port"][src]) for r in rr]
        if not pts:
            continue
        cum = x.get("p_net", 0.0) - sum(v for _, v in pts)
        t0 = min((i["t0"] for i in rr[0].get("items", [])), default=pts[0][0])
        curve = [[str(t0)[:16], round(cum, 2)]]                # началото: прогнозата преди първия оценен час
        for t, v in pts:
            cum += v
            curve.append([str(t)[:16], round(cum, 2)])
        if len(curve) > maxpts:
            step = len(curve) / maxpts
            curve = [curve[int(i * step)] for i in range(maxpts)] + [curve[-1]]
        out[src] = curve
    return out


def _cot():
    raw = _load(os.path.join(C.DATA, "cot.json"), {}) or {}
    out = {}
    for cur, rows in raw.items():
        if not rows:
            continue
        net = [(r[0], (r[1] - r[2]) / r[3] if r[3] else 0.0) for r in rows]
        last = net[-156:]                                   # ~3 години седмични отчети
        lo, hi = min(x[1] for x in last), max(x[1] for x in last)
        idx = (net[-1][1] - lo) / (hi - lo) * 100 if hi > lo else 50.0
        out[cur] = {"date": rows[-1][0], "net_pct_oi": round(net[-1][1] * 100, 1), "index_3y": round(idx, 0),
                    "hist": [[d, round(v * 100, 2)] for d, v in last]}
    return out


def _calendar():
    ev = D.load_calendar()
    now = pd.Timestamp.now(tz="UTC").timestamp()
    sel = [e for e in ev if now - 3 * 86400 <= e.get("t", 0) <= now + 8 * 86400]
    return sorted(sel, key=lambda e: e["t"])


def _sources(dc, macro, cot, cal, fetch):
    """Източниците на данни, тяхната цена и кога последно са дали данни."""
    syms = (dc or {}).get("symbols", {})
    last_bar = max((v.get("last") or "" for v in syms.values()), default=None)
    def ml(k):
        return (macro.get(k) or {}).get("last", [None])[0]
    cal_last = max((e["t"] for e in D.load_calendar() if e.get("actual")), default=None)
    return [
        {"id": "dukascopy", "name": "Dukascopy datafeed", "what": "Часови свещи bid/ask от 2016 г. и тикове за последните часове (8 инструмента)",
         "kind": "котировки", "official": "швейцарска банка, публичен поток", "cost": 0, "key": False, "freq": "всеки час",
         "last": last_bar, "url": "https://www.dukascopy.com/swiss/english/marketwatch/historical/"},
        {"id": "yahoo", "name": "Yahoo Finance", "what": "Котировки на живо в сайта (~1 мин) и дневни цени за сверка на данните",
         "kind": "котировки", "official": "неофициален API", "cost": 0, "key": False, "freq": "на живо / дневно",
         "last": fetch.get("crosscheck"), "url": "https://finance.yahoo.com"},
        {"id": "ecb", "name": "ЕЦБ (Frankfurter API)", "what": "Официални дневни референтни курсове на ЕЦБ (втори източник за FX)",
         "kind": "котировки", "official": "официален", "cost": 0, "key": False, "freq": "дневно, ~16:00 CET",
         "last": None, "url": "https://www.frankfurter.app"},
        {"id": "fred", "name": "FRED (Фед на Сейнт Луис)", "what": "Лихва 2г. САЩ, реална лихва 10г., доларов индекс, лихви на OECD",
         "kind": "макро", "official": "официален", "cost": 0, "key": False, "freq": "дневно",
         "last": ml("us2y"), "url": "https://fred.stlouisfed.org"},
        {"id": "bis", "name": "BIS", "what": "Лихви на 6-те централни банки (USD, EUR, GBP, JPY, AUD, CAD)",
         "kind": "макро", "official": "официален", "cost": 0, "key": False, "freq": "дневно",
         "last": ml("policy_USD"), "url": "https://data.bis.org"},
        {"id": "cftc", "name": "CFTC COT", "what": "Позиции на големите спекуланти и хеджърите (седмично)",
         "kind": "макро", "official": "официален", "cost": 0, "key": False, "freq": "седмично (петък)",
         "last": max((v["date"] for v in cot.values()), default=None), "url": "https://publicreporting.cftc.gov"},
        {"id": "ff", "name": "Forex Factory календар", "what": "Икономически новини: време, прогноза, предишна и реална стойност",
         "kind": "новини", "official": "агрегатор", "cost": 0, "key": False, "freq": "всеки час",
         "last": str(pd.Timestamp(cal_last, unit="s", tz="UTC")) if cal_last else None, "url": "https://www.forexfactory.com/calendar"},
        {"id": "cb_rss", "name": "Фед и ЕЦБ (прессъобщения)", "what": "Официални съобщения на централните банки на живо в сайта",
         "kind": "новини", "official": "официален", "cost": 0, "key": False, "freq": "на живо",
         "last": None, "url": "https://www.federalreserve.gov/feeds/feeds.htm"},
    ]


def _bars():
    h1, d1 = {}, {}
    for sym in D.available():
        x = D.load_h1(sym)
        r = x.iloc[-720:]
        h1[sym] = [[str(t)[:16], round(o, 6), round(h, 6), round(lo, 6), round(c, 6)]
                   for t, o, h, lo, c in zip(r.index, r.open, r.high, r.low, r.close)]
        d = D.resample(x, "D1")
        d1[sym] = [[str(t)[:10], round(o, 6), round(h, 6), round(lo, 6), round(c, 6)]
                   for t, o, h, lo, c in zip(d.index, d.open, d.high, d.low, d.close)]
    return h1, d1


def _typical_move():
    """Типичното движение за час по инструмент (медиана на |промяната| за последните ~30 дни), б.т."""
    out = {}
    for sym in D.available():
        try:
            c = D.load_h1(sym).close.iloc[-720:]
            out[sym] = round(float((c.pct_change().abs() * 1e4).median()), 2)
        except Exception:
            pass
    return out


def _sim(rep, fw, flog):
    """Пакетът на симулатора (sim.json): сметките, мета данни за агентите и Скептика, контекст за обясненията."""
    from . import sim as SIM
    from .modules import MODULES
    st = _load(SIM.ACC, {}) or {}
    if not st:
        return None
    nsym = st.get("n_sym") or 8
    accs = {}
    for src, a in (st.get("accounts") or {}).items():
        accs[src] = {k: a.get(k) for k in ("n", "wins", "gross", "cost", "net", "best", "worst", "hours")}
        accs[src]["equity_bps"] = round(SIM.equity_bps(a, nsym), 3)
        accs[src]["open"] = {sym: {k: p.get(k) for k in ("dir", "t_in", "px_in", "cost_in", "gross", "hours", "mfe", "mae",
                                                          "px_now", "t_now", "regime_in", "events")}
                             for sym, p in a.get("open", {}).items()}
        # сделките - компактно: [инстр., посока, вход t, вход цена, изход t, изход цена, часове, бруто, разходи, нето,
        #                         най-добро, най-лошо, режим при входа, защо е затворена, новини по време на сделката]
        accs[src]["trades"] = [[t["sym"], t["dir"], t["t_in"][:16], t["px_in"], t["t_out"][:16], t["px_out"], t["hours"],
                                t["gross"], t["cost"], t["net"], t["mfe"], t["mae"], t.get("regime_in"), t.get("why"),
                                t.get("events", [])] for t in a.get("trades", [])[-100:]]
    mods = {f"{m['module']} {m['tf']}": m for m in rep.get("modules", [])}
    mn = rep.get("model_now") or {}
    rej = {f"{x['module']} {x['tf']}": x for x in (mn.get("rejected") or [])}
    appr = {f"{x['module']} {x['tf']}": x for x in (mn.get("streams") or [])}
    meta = {}
    for src in accs:
        if src == "ДВИГАТЕЛ":
            meta[src] = {"kind": "engine", "name": "Централен двигател", "status": "ДВИГАТЕЛ"}
            continue
        if src == "КУПИ И ДРЪЖ":
            meta[src] = {"kind": "bench", "name": "Купи и дръж", "status": "БЕНЧМАРК"}
            continue
        mod, tf = src.rsplit(" ", 1)
        m = mods.get(src, {})
        o = m.get("oos") or {}
        why = (rej.get(src) or {}).get("why")
        if not why and m.get("notes"):
            why = "; ".join(n[1] for n in m["notes"][:2] if isinstance(n, (list, tuple)) and len(n) > 1)
        meta[src] = {"kind": "control" if mod == "random" else "module", "module": mod, "tf": tf,
                     "name": (MODULES.get(mod) or (None, mod))[1], "status": m.get("status") or "–",
                     "in_model": src in appr, "why": why, "oos_sharpe": o.get("sharpe"), "oos_t": o.get("tstat"),
                     "oos_win": o.get("win"), "by_regime": m.get("by_regime") or {}}
    return {"updated": st.get("updated"), "start": st.get("start"), "capital": st.get("capital", 10000.0), "n_sym": nsym,
            "accounts": accs, "meta": meta, "typ": _typical_move(),
            "skeptic": {"t_min": mn.get("t_min"), "approved": sorted(appr), "rejected": len(rej),
                        "model_from": mn.get("from"), "model_to": mn.get("to")}}


def _with_events(rows):
    """Добавя силните новини по време на всеки оценен час (за обясненията „защо“)."""
    from . import sim as SIM
    at = SIM._events_fn()
    for r in rows:
        for it in r.get("items", []):
            it["ev"] = at(it["sym"], it["t0"], it["t1"])
    return rows


def main():
    os.makedirs(WEB, exist_ok=True)
    out = C.OUT
    rep = _slim_report(_load(os.path.join(out, "report.json"), {}) or {})
    st = _load(os.path.join(out, "paper_state.json"), {}) or {}
    st.pop("last", None)
    log = []
    lp = os.path.join(out, "paper_log.jsonl")
    if os.path.exists(lp):
        for x in open(lp, encoding="utf-8").read().splitlines()[-3000:]:
            try:
                e = json.loads(x)
                log.append([e["t"][:16], e["equity"]])
            except (ValueError, KeyError):
                pass
    vers = _load(os.path.join(out, "versions.json"), []) or []
    for v in vers:
        v.pop("modules", None)
    fw = _load(os.path.join(out, "forward", "state.json"), {}) or {}
    rows = []
    fp = os.path.join(out, "forward", "log.jsonl")
    if os.path.exists(fp):
        for x in open(fp, encoding="utf-8").read().splitlines():
            try:
                rows.append(json.loads(x))
            except ValueError:
                pass
    flog = _with_events(rows[-72:])
    curve_h = _forward_hourly(rows, fw.get("summary") or [])
    dc = _load(os.path.join(out, "datacheck.json"), {}) or {}
    macro, cot, cal = _macro(), _cot(), _calendar()
    fetch = _load(os.path.join(C.DATA, "fetch_log.json"), {}) or {}
    usage = _load(os.path.join(out, "usage.json"), {}) or {}
    mn = rep.get("model_now") or {}
    agents = {
        "regime": {s: {"regime": a.get("regime"), "score": a.get("score"), "target": a.get("target"), "conflict": a.get("conflict")}
                   for s, a in (st.get("analysis") or {}).items()},
        "skeptic": {"t_min": mn.get("t_min"), "approved": len(mn.get("streams") or []), "rejected": len(mn.get("rejected") or []),
                    "status": {k: sum(1 for m in rep.get("modules", []) if m["status"] == k and m["module"] != "random")
                               for k in ("ПРЕМИНАВА", "СЪМНИТЕЛЕН", "ОТХВЪРЛЕН", "ОТХВЪРЛЕН (грешка)")}},
        "fusion": {"streams": mn.get("streams") or [], "from": mn.get("from"), "to": mn.get("to")},
    }
    bundle = {
        "generated": str(pd.Timestamp.now(tz="UTC").floor("s")),
        "run": {"id": os.environ.get("GITHUB_RUN_ID"), "sha": (os.environ.get("GITHUB_SHA") or "")[:7],
                "event": os.environ.get("GITHUB_EVENT_NAME")},
        "rep": rep, "paper": st, "trades": (_load(os.path.join(out, "paper_trades.json"), []) or [])[-500:],
        "orders": (_load(os.path.join(out, "paper_orders.json"), []) or [])[-300:], "log": log, "dc": dc,
        "tests": _load(os.path.join(out, "tests.json"), {}) or {}, "versions": vers,
        "audit": _load(os.path.join(HERE, "audit_findings.json"), {}) or {},
        "parity": {k: v for k, v in (_load(os.path.join(out, "audit", "parity_v2_vs_v3.json"), {}) or {}).items() if k != "modules"},
        "forward": {"start": fw.get("start"), "updated": fw.get("updated"), "model": fw.get("model"),
                    "model_changes": fw.get("model_changes"), "summary": fw.get("summary") or [], "recent": flog,
                    "curve_h": curve_h},
        "agents": agents, "macro": macro, "cot": cot, "calendar": cal,
        "sources": _sources(dc, macro, cot, cal, fetch), "costs": _load(os.path.join(HERE, "infra_costs.json"), {}) or {},
        "usage": usage,
    }
    _save("bundle.json", bundle)
    sim = _sim(rep, fw, flog)
    if sim:
        _save("sim.json", sim)
    h1, d1 = _bars()
    _save("bars_h1.json", h1)
    changed = _save("bars_d1.json", d1)
    sz = {n: os.path.getsize(os.path.join(WEB, n)) // 1024 for n in os.listdir(WEB)}
    print("уеб пакет ->", WEB, sz, "(дневните свещи са обновени)" if changed else "")


if __name__ == "__main__":
    main()
