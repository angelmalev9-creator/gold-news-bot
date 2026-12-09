#!/usr/bin/env python3
"""Forward testing в реално време (само PAPER, без брокер, без LLM):  python -m fx_engine.forward

Пуска се всеки час след paper стъпката (paper.py вече е изчислил решенията на всички модули и двигателя).

Как работи (и защо е честно):
  1. ПРОГНОЗА: за всеки инструмент и всеки източник (двигателят, всеки модул, случайната контрола и
     бенчмарк "винаги купува") се записва посоката (-1/0/+1) в момента t = затварянето на последната
     H1 свещ, ЗАЕДНО с цената и версията на модела. Записът става ПРЕДИ следващата свещ да съществува.
  2. ОЦЕНКА: при следващото пускане, когато има нова затворена свещ, прогнозата се сравнява с реалното
     движение от t до новото затваряне. Разход се плаща при всяка смяна на посоката (половин спред +
     приплъзване на страна - същото като в бектеста).
  3. Нищо не се преизчислява назад: веднъж записана, прогнозата не се променя. Затова това са
     напълно нови данни, които моделите не са виждали при настройката си.

Файлове (data/fx_engine/forward/):
  state.json   - последните прогнози (чакат оценка) + натрупана статистика по източник
  log.jsonl    - по един ред за всеки час: прогнози и резултат (в git се пазят последните 2000 реда;
                 Supabase пази цялата история)
"""
import json
import math
import os

import pandas as pd

from . import config as C
from . import data as D

FDIR = os.path.join(C.OUT, "forward")
STATE = os.path.join(FDIR, "state.json")
LOG = os.path.join(FDIR, "log.jsonl")
KEEP_LOG = 2000
MAX_GAP_H = 96          # по-голяма дупка в данните -> не оценяваме (както в бектеста)
ENGINE, LONG = "ДВИГАТЕЛ", "КУПИ И ДРЪЖ"


def _load(p, d):
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            try:
                return json.load(f)
            except ValueError:
                return d
    return d


def _save(p, obj):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def model_version():
    rep = _load(os.path.join(C.OUT, "report.json"), {})
    return {"report": rep.get("generated"), "version": rep.get("version"), "code": rep.get("code"),
            "data_last": (rep.get("periods") or {}).get("last")}


def forecasts(analysis):
    """Посоката на всеки източник за всеки инструмент от анализа на paper.py."""
    out = {}
    for sym, a in analysis.items():
        d = {ENGINE: int(a["target"]), LONG: 1}
        for v in a.get("votes", []):
            d[f"{v['module']} {v['tf']}"] = int(v["vote"])
        out[sym] = {"t": a["t"], "close": a["close"], "regime": a.get("regime"), "dirs": d}
    return out


def half_cost_bps(sym, close, spread):
    return (spread / 2 + C.EXTRA[sym]) / close * 1e4


def _blank():
    # pn/psum/psq: часовият портфейл (за t-статистиката); daily: нето б.т. по дни (за кривата)
    return {"n": 0, "hits": 0, "gross_bps": 0.0, "cost_bps": 0.0, "net_bps": 0.0, "changes": 0, "hours": 0,
            "pn": 0, "psum": 0.0, "psq": 0.0, "daily": {}, "by_sym": {}}


def update(state, fc, spreads, now):
    """Оценява чакащите прогнози спрямо новите цени и записва новите прогнози. Връща реда за лога."""
    last = state.setdefault("last", {})
    stats = state.setdefault("stats", {})
    row = {"t_eval": str(now), "model": state.get("model"), "items": []}
    port = {}                                         # източник -> списък нето б.т. по инструменти (за портфейла)
    for sym, f in fc.items():
        prev = last.get(sym)
        if prev and pd.Timestamp(f["t"]) > pd.Timestamp(prev["t"]):
            gap = (pd.Timestamp(f["t"]) - pd.Timestamp(prev["t"])).total_seconds() / 3600
            ret = f["close"] / prev["close"] - 1
            item = {"sym": sym, "t0": prev["t"], "t1": f["t"], "p0": prev["close"], "p1": f["close"],
                    "ret_bps": round(ret * 1e4, 2), "regime": prev.get("regime"), "dirs": prev["dirs"], "skipped": gap > MAX_GAP_H}
            row["items"].append(item)
            if gap <= MAX_GAP_H:
                for src, d in prev["dirs"].items():
                    s = stats.setdefault(src, _blank())
                    cost = prev.get("cost", {}).get(src, 0.0)
                    gross = d * ret * 1e4
                    net = gross - cost
                    s["hours"] += 1
                    s["gross_bps"] = round(s["gross_bps"] + gross, 3)
                    s["cost_bps"] = round(s["cost_bps"] + cost, 3)
                    s["net_bps"] = round(s["net_bps"] + net, 3)
                    if d:
                        s["n"] += 1
                        s["hits"] += int(d * ret > 0)
                    bs = s["by_sym"].setdefault(sym, [0, 0, 0.0])   # [n, hits, net_bps]
                    if d:
                        bs[0] += 1
                        bs[1] += int(d * ret > 0)
                    bs[2] = round(bs[2] + net, 3)
                    port.setdefault(src, []).append(net)
        if prev and pd.Timestamp(f["t"]) <= pd.Timestamp(prev["t"]):
            continue        # няма нова свещ: прогнозата за тази свещ вече е записана, чакащият ѝ разход се пази
        # нова прогноза (разходът се плаща, ако посоката се сменя спрямо предишната)
        hc = half_cost_bps(sym, f["close"], spreads.get(sym, 0.0))
        cost = {}
        for src, d in f["dirs"].items():
            stats.setdefault(src, _blank())          # всеки източник се вижда от първия час (вкл. ДВИГАТЕЛ с 0)
            pd_ = (prev or {}).get("dirs", {}).get(src, 0)
            if d != pd_:
                cost[src] = round(abs(d - pd_) * hc, 3)
                stats.setdefault(src, _blank())["changes"] += 1
        last[sym] = {**f, "cost": cost, "made": str(now)}
    # портфейл с равни тегла: средното нето по инструменти за този час
    tkey = max((it["t1"] for it in row["items"]), default=str(now))
    day = str(D.session_day(pd.DatetimeIndex([pd.Timestamp(tkey)]))[0].date())
    row["port"] = {}
    for src, xs in port.items():
        v = sum(xs) / len(fc)
        row["port"][src] = round(v, 3)
        s = stats[src]
        s["pn"] += 1
        s["psum"] = round(s["psum"] + v, 4)
        s["psq"] = round(s["psq"] + v * v, 4)
        s["daily"][day] = round(s["daily"].get(day, 0.0) + v, 3)
    row["forecasts"] = {sym: {"t": last[sym]["t"], "close": last[sym]["close"], "regime": last[sym].get("regime"),
                              "dirs": {k: v for k, v in last[sym]["dirs"].items() if v}}
                        for sym in fc if sym in last}
    return row


def sources_in(rows):
    """Всички източници, срещани в лога (гласовете в items са пълни - и нулевите)."""
    out = set()
    for r in rows:
        for it in r.get("items", []):
            out |= set(it.get("dirs", {}))
        for f in r.get("forecasts", {}).values():
            out |= set(f.get("dirs", {}))
    return out


def replay(rows, spread_at, srcs=None):
    """Пресмята статистиката наново от записаните прогнози (без да ги променя): същите посоки и цени,
    разходите - от спреда на съответната свещ. Връща (stats, last, новите редове за лога)."""
    srcs = sorted(srcs or sources_in(rows))
    st = {"stats": {}, "last": {}}
    reg = {(it["sym"], it["t0"]): it.get("regime") for r in rows for it in r.get("items", [])}
    out = []
    for r in rows:
        fc = {sym: {"t": f["t"], "close": f["close"], "regime": f.get("regime") or reg.get((sym, f["t"])),
                    "dirs": {k: int(f["dirs"].get(k, 0)) for k in srcs}} for sym, f in r.get("forecasts", {}).items()}
        st["model"] = r.get("model")
        new = update(st, fc, {sym: spread_at(sym, f["t"]) for sym, f in fc.items()}, pd.Timestamp(r["t_eval"]))
        out.append({**r, "port": new["port"]})
    return st["stats"], st["last"], out


def _spread_at(sym, t):
    try:
        sp = D.load_h1(sym).spread
        t = pd.Timestamp(t)
        return float(sp.loc[t]) if t in sp.index else float(sp[sp.index <= t].iloc[-1])
    except Exception:
        return 0.0


MIN_HOURS = 50          # под толкова оценени часа t-статистиката не се смята за доказателство


def summary(state):
    """Обобщение по източник: точност, нето б.т., t-статистика на часовия портфейл, p на точността.
    p_* са в единици на портфейла с равни тегла (сумата по инструменти / броя им) - същото като кривата."""
    out = []
    nsym = max(int(state.get("n_sym") or 8), 1)
    for src, s in state.get("stats", {}).items():
        n = s["pn"]
        mu = s["psum"] / n if n else 0.0
        var = (s["psq"] - n * mu * mu) / (n - 1) if n > 1 else 0.0
        sd = math.sqrt(max(var, 0.0))
        t = mu / sd * math.sqrt(n) if sd > 0 else 0.0
        hr = s["hits"] / s["n"] if s["n"] else None
        # двустранен биномен тест за точността срещу 50% (нормално приближение)
        z = (s["hits"] - s["n"] / 2) / math.sqrt(s["n"] / 4) if s["n"] else 0.0
        pval = math.erfc(abs(z) / math.sqrt(2)) if s["n"] else None
        cum, curve = 0.0, []
        for dk in sorted(s["daily"]):
            cum += s["daily"][dk]
            curve.append([dk, round(cum, 2)])
        out.append({"source": src, "hours": n, "n": s["n"], "hit_rate": round(hr, 4) if hr is not None else None,
                    "p_hit": round(pval, 4) if pval is not None else None, "net_bps": round(s["net_bps"], 1),
                    "gross_bps": round(s["gross_bps"], 1), "cost_bps": round(s["cost_bps"], 1), "changes": s["changes"],
                    "p_gross": round(s["gross_bps"] / nsym, 2), "p_cost": round(s["cost_bps"] / nsym, 2),
                    "p_net": round(s["psum"], 2), "enough": n >= MIN_HOURS,
                    "t": round(t, 2), "mean_bps_h": round(mu, 3), "curve": curve,
                    "by_sym": {k: {"n": v[0], "hit_rate": round(v[1] / v[0], 3) if v[0] else None, "net_bps": round(v[2], 1)}
                               for k, v in s["by_sym"].items()}})
    out.sort(key=lambda x: ({ENGINE: 0, LONG: 1}.get(x["source"], 2), -x["p_net"]))
    return out


def main():
    os.makedirs(FDIR, exist_ok=True)
    ps = _load(os.path.join(C.OUT, "paper_state.json"), {})
    an = ps.get("analysis") or {}
    if not an:
        print("forward: няма анализ (първо python -m fx_engine.paper)")
        return
    now = pd.Timestamp.now(tz="UTC").floor("s")
    state = _load(STATE, {})
    mv = model_version()
    if not state:
        state = {"start": str(now), "model": mv, "model_changes": [[str(now), mv]], "stats": {}, "last": {}}
    elif state.get("model", {}).get("report") != mv.get("report"):
        state["model_changes"].append([str(now), mv])          # седмичното преобучение се записва
        state["model"] = mv
    spreads = {}
    for sym in an:
        try:
            spreads[sym] = float(D.load_h1(sym).spread.iloc[-1])
        except Exception:
            spreads[sym] = 0.0
    state["n_sym"] = len(an)
    if state.get("cost_fix") != 1 and os.path.exists(LOG):
        # еднократно: при свещ без промяна чакащият разход се губеше (поправено в update); статистиката
        # се пресмята наново от записаните прогнози - посоките и цените не се променят
        rows = [json.loads(x) for x in open(LOG, encoding="utf-8").read().splitlines() if x.strip()]
        if rows:
            state["stats"], state["last"], rows2 = replay(rows, _spread_at)
            with open(LOG, "w", encoding="utf-8") as f:
                f.write("\n".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) for x in rows2) + "\n")
            print(f"forward: статистиката е пресметната наново от {len(rows)} записани часа (поправка на разходите)")
        state["cost_fix"] = 1
    row = update(state, forecasts(an), spreads, now)
    state["updated"] = str(now)
    state["summary"] = summary(state)
    _save(STATE, state)
    lines = open(LOG, encoding="utf-8").read().splitlines()[-(KEEP_LOG - 1):] if os.path.exists(LOG) else []
    with open(LOG, "w", encoding="utf-8") as f:
        f.write("\n".join(lines + [json.dumps(row, ensure_ascii=False, separators=(",", ":"))]) + "\n")
    scored = sum(1 for it in row["items"] if not it["skipped"])
    eng = next((x for x in state["summary"] if x["source"] == ENGINE), None)
    print(f"forward: оценени {scored} инструмента, нови прогнози {len(an)}; от {state['start'][:16]}"
          + (f"; двигател {eng['n']} активни часа, нето {eng['net_bps']} б.т." if eng else ""))


if __name__ == "__main__":
    main()
