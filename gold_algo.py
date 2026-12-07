#!/usr/bin/env python3
"""
„Gold algo“ от видеото в TikTok (@thequantbuilder): три прости идеи на един пазар, само покупки, дневни бари.
  1. Моментум: ако златото расте от месеци (цената е над тази преди L дни), държиш.
  2. Тренд: търгуваш само по посоката на големия тренд (цената е над дългата средна), никога срещу него.
  3. Пробив: когато златото пробие нов връх (най-високото за N дни), влизаш; излизаш с плъзгащ стоп.
Всяка от трите кара 1/3 от сметката, без ливъридж. Видеото твърди +392% от 2019 при +205% само за държане
на злато и най-лоша просадка -22% (при -25% за златото).

Честна проверка: настройките се избират САМО по 2006-2018, а резултатът се гледа от 2019 насам.
  python gold_algo.py        # бектест + отчет в data/gold_algo_report.json
"""
import json
import math
import os
import sys
import time
from datetime import datetime, timezone

import gold_bot as gb
from million_moves import atr, sma

COST = 0.0005            # 0.05% на всяка покупка/продажба (спред + комисиона)
SPLIT = int(datetime(2019, 1, 1, tzinfo=timezone.utc).timestamp())
REPORT = os.path.join(gb.DATA, "gold_algo_report.json")
STATE = os.path.join(gb.DATA, "gold_algo_state.json")


# ------------------------------------------------------------------ трите крака: позиция 0/1 за всеки ден (решена при затварянето)
def leg_momentum(bars, look=126):
    c = [b["c"] for b in bars]
    return [1 if i >= look and c[i] > c[i - look] else 0 for i in range(len(c))]


def leg_trend(bars, n=200):
    c = [b["c"] for b in bars]
    m = sma(c, n)
    return [1 if m[i] is not None and c[i] > m[i] else 0 for i in range(len(c))]


def leg_breakout(bars, n=100, k=3.0):
    """Вход при затваряне над най-високия връх от последните n дни; изход при плъзгащ стоп k x ATR(20) от най-високото затваряне."""
    A = atr(bars, 20)
    pos, on, best = [], 0, 0.0
    for i, b in enumerate(bars):
        if on:
            best = max(best, b["c"])
            if b["c"] < best - k * A[i]:
                on = 0
        elif i >= n and A[i] is not None and b["c"] > max(x["h"] for x in bars[i - n:i]):
            on, best = 1, b["c"]
        pos.append(on)
    return pos


LEGS = {"momentum": ("Моментум", leg_momentum, [dict(look=l) for l in (63, 126, 252)]),
        "trend": ("Тренд", leg_trend, [dict(n=n) for n in (50, 100, 200)]),
        "breakout": ("Пробив на нов връх", leg_breakout, [dict(n=n, k=k) for n in (55, 100, 252) for k in (3.0, 4.0)])}
VIDEO = {"momentum": dict(look=126), "trend": dict(n=200), "breakout": dict(n=252, k=3.0)}   # най-близко до думите във видеото


# ------------------------------------------------------------------ сметка
def equity(bars, pos, start_i=0, end_i=None, cap=1.0):
    """Капитал по дни: позицията от затварянето на ден i носи доходността до затварянето на i+1."""
    end_i = len(bars) if end_i is None else end_i
    eq, out, trades, cur, held = cap, [cap], [], None, pos[start_i - 1] if start_i > 0 else 0
    if held:
        cur = {"entry_t": bars[start_i]["t"], "entry": bars[start_i]["c"]}
    for i in range(start_i, end_i - 1):
        p = pos[i]
        if p != held:
            eq *= 1 - COST
            if p:
                cur = {"entry_t": bars[i]["t"], "entry": bars[i]["c"]}
            elif cur:
                trades.append(dict(cur, exit_t=bars[i]["t"], exit=bars[i]["c"], ret=round(100 * (bars[i]["c"] / cur["entry"] - 1), 2)))
                cur = None
            held = p
        eq *= 1 + p * (bars[i + 1]["c"] / bars[i]["c"] - 1)
        out.append(eq)
    if cur:
        cur.update(open=True, ret=round(100 * (bars[end_i - 1]["c"] / cur["entry"] - 1), 2))
        trades.append(cur)
    return out, trades


def metrics(curve, t0, t1):
    peak, dd = curve[0], 0.0
    for v in curve:
        peak = max(peak, v)
        dd = max(dd, 1 - v / peak)
    yrs = max((t1 - t0) / (365.25 * 86400), 1e-9)
    tot = curve[-1] / curve[0] - 1
    rets = [curve[i + 1] / curve[i] - 1 for i in range(len(curve) - 1)]
    mu = sum(rets) / len(rets) if rets else 0
    sd = math.sqrt(sum((r - mu) ** 2 for r in rets) / len(rets)) if rets else 0
    return {"total_pct": round(100 * tot, 1), "cagr_pct": round(100 * ((1 + tot) ** (1 / yrs) - 1), 1),
            "max_dd_pct": round(100 * dd, 1), "sharpe": round(mu / sd * math.sqrt(252), 2) if sd else None}


def combo(curves):
    """Трите крака с по 1/3 от сметката (всеки си расте отделно)."""
    return [sum(c[i] for c in curves) / len(curves) for i in range(len(curves[0]))]


def backtest(bars):
    t = [b["t"] for b in bars]
    k = next(i for i, x in enumerate(t) if x >= SPLIT)
    rows, pick = [], {}
    for key, (name, fn, grid) in LEGS.items():
        res = []
        for g in grid:
            pos = fn(bars, **g)
            ci, _ = equity(bars, pos, 260, k + 1)
            co, tr = equity(bars, pos, k)
            res.append((g, metrics(ci, t[260], t[k]), metrics(co, t[k], t[-1]), tr))
        best = max(res, key=lambda r: (r[1]["sharpe"] or -9))           # избор само по 2006-2018
        pick[key] = best[0]
        for g, mi, mo, tr in res:
            rows.append({"leg": key, "name": name, "params": g, "is": mi, "oos": mo, "picked": g is best[0],
                         "video": g == VIDEO[key], "trades": len([x for x in tr if not x.get("open")])})
    out = {}
    for label, prm in (("picked", pick), ("video", VIDEO)):
        curves, legs = [], {}
        for key, (name, fn, _) in LEGS.items():
            pos = fn(bars, **prm[key])
            c, tr = equity(bars, pos, k)
            curves.append(c)
            legs[key] = {"name": name, "params": prm[key], "m": metrics(c, t[k], t[-1]), "trades": tr[-40:], "now": pos[-1]}
        cc = combo(curves)
        out[label] = {"legs": legs, "m": metrics(cc, t[k], t[-1]), "curve": [round(v, 4) for v in cc]}
        if label == "video":                         # за сравнение: всеки крак с целия капитал (до 3x при три сигнала)
            P = [fn(bars, **prm[key]) for key, (name, fn, _) in LEGS.items()]
            eq, lev = 1.0, [1.0]
            for i in range(k, len(bars) - 1):
                n = sum(x[i] for x in P)
                ch = sum(abs(x[i] - x[i - 1]) for x in P)
                eq *= (1 + n * (bars[i + 1]["c"] / bars[i]["c"] - 1)) * (1 - COST * ch)
                lev.append(eq)
            out["lev"] = {"m": metrics(lev, t[k], t[-1]), "curve": [round(v, 4) for v in lev]}
    hold = [b["c"] / bars[k]["c"] for b in bars[k:]]
    years = {}
    for y in range(datetime.fromtimestamp(t[k], tz=timezone.utc).year, datetime.fromtimestamp(t[-1], tz=timezone.utc).year + 1):
        idx = [i for i in range(k, len(t)) if datetime.fromtimestamp(t[i], tz=timezone.utc).year == y]
        if len(idx) > 5:
            a, b = idx[0] - k, idx[-1] - k
            years[y] = {"algo": round(100 * (out["picked"]["curve"][b] / out["picked"]["curve"][max(a - 1, 0)] - 1), 1),
                        "video": round(100 * (out["video"]["curve"][b] / out["video"]["curve"][max(a - 1, 0)] - 1), 1),
                        "gold": round(100 * (hold[b] / hold[max(a - 1, 0)] - 1), 1)}
    return {"generated": int(time.time()), "from": t[0], "split": t[k], "to": t[-1], "rows": rows,
            "picked": out["picked"], "video": out["video"], "lev": out["lev"], "hold": {"m": metrics(hold, t[k], t[-1]), "curve": [round(v, 4) for v in hold]},
            "t": t[k:], "years": years}


def fetch_daily():
    import wsb
    bars = wsb.fetch("20y", "1d")
    out = []
    for b in bars:                                   # Yahoo понякога дава два бара за един ден
        if out and time.gmtime(out[-1]["t"])[:3] == time.gmtime(b["t"])[:3]:
            out[-1] = b
        else:
            out.append(b)
    return out


# ------------------------------------------------------------------ демо сметка на живо
def _thin(rep, step=5):
    """За таблото: всяка 5-та точка от кривите (метриките са смятани върху всички дни)."""
    n = len(rep["t"])
    idx = list(range(0, n, step))
    if idx[-1] != n - 1:
        idx.append(n - 1)
    out = dict(rep, t=[rep["t"][i] for i in idx])
    for k in ("picked", "video", "lev", "hold"):
        out[k] = dict(rep[k], curve=[rep[k]["curve"][i] for i in idx])
    return out


def run_step(cfg=gb.CFG, px=None, fx=None):
    """Сметка €10 000, по 1/3 на крак. При старта поема позициите, които системата държи в момента."""
    now = int(time.time())
    st = None
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            st = json.load(f)
    rep = None
    if os.path.exists(REPORT):
        with open(REPORT, encoding="utf-8") as f:
            rep = json.load(f)
    allb = fetch_daily()
    px = px or allb[-1]["c"]
    bars = [b for b in allb if b["t"] + 20 * 3600 <= now]       # само затворени дневни свещи (GC=F затваря ~21-22 UTC)
    if not rep or now - rep.get("generated", 0) > 6 * 3600:
        rep = backtest(bars)
        with open(REPORT, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False)
    prm = rep["video"]["legs"]
    if st is None:
        st = {"started": now, "start_t": bars[-1]["t"]}
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(st, f)
    k = next((i for i, b in enumerate(bars) if b["t"] >= st["start_t"]), len(bars) - 1)
    cap = cfg["start_balance"] / 3
    legs, total, trades = [], 0.0, []
    for key, (name, fn, _) in LEGS.items():
        pos = fn(bars, **prm[key]["params"])
        c, tr = equity(bars, pos, k)
        val = cap * c[-1]
        on = pos[-1]
        if on:                                       # плаващо до текущата цена
            val *= px / bars[-1]["c"]
        total += val
        for x in tr:
            x["leg"] = name
        trades += tr
        legs.append({"key": key, "name": name, "params": prm[key]["params"], "pos": on, "value": round(val, 2),
                     "pnl": round(val - cap, 2)})
    return {"started": st["started"], "start_t": st["start_t"], "legs": legs, "balance": round(total, 2),
            "pnl": round(total - cfg["start_balance"], 2), "trades": trades, "px": px, "bt": _thin(rep),
            "exposure": round(sum(l["pos"] for l in legs) / 3 * 100)}


def main():
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    bars = fetch_daily()
    rep = backtest(bars)
    print(f"дневни бари {gb.ts(rep['from'])} .. {gb.ts(rep['to'])}, проверка от {gb.ts(rep['split'])}")
    for r in rep["rows"]:
        print(f"{r['name']:20} {str(r['params']):28} IS {r['is']['cagr_pct']:>6}%/г DD {r['is']['max_dd_pct']:>5}% Sh {r['is']['sharpe']} | "
              f"2019+ {r['oos']['total_pct']:>7}% DD {r['oos']['max_dd_pct']:>5}% Sh {r['oos']['sharpe']} {'<- избран' if r['picked'] else ''}{' (видео)' if r['video'] else ''}")
    for lab in ("video", "picked"):
        print(lab, rep[lab]["m"], {k: v["params"] for k, v in rep[lab]["legs"].items()})
    print("с целия капитал на крак (до 3x)", rep["lev"]["m"])
    print("само държане", rep["hold"]["m"])
    print("години", rep["years"])
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False)


if __name__ == "__main__":
    main()
