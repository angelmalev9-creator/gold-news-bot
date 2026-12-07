#!/usr/bin/env python3
"""
ICT Silver Bullet на злато (5-мин бари), по видеото "ICT Silver Bullet Strategy Explained" (Nora Trading).

Правила (видяни кадър по кадър във видеото, пример 11 юни 2026):
  1. Референтен диапазон: high и low от 8:30 до 10:00 ч. Ню Йорк ("earlier high" / "earlier low").
  2. Прозорец 10:00-11:00 NY: свещ с фитил под earlier low, който затваря обратно над него (sweep
     на ликвидността отдолу) -> търсим BUY. Фитил над earlier high и затваряне обратно -> SELL.
  3. След sweep-а, пак в прозореца, се появява Fair Value Gap в обратната посока
     (бичи FVG: low на свещ 3 > high на свещ 1).
  4. Вход: лимит, когато цената се върне в гапа (на средата му), до 11:00.
     Стоп: под фитила на sweep-а. Цел: срещуположният край на диапазона (earlier high за BUY).
  Ако целта не е ударена, сделката се затваря в 16:00 NY. Риск €100 на сделка, $0.40/oz разходи.

  python silver_bullet.py     # бектест на последните 60 дни (Yahoo дава 5-мин бари само толкова)
"""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import gold_bot as gb

P = dict(ref=("08:30", "10:00"), window=("10:00", "11:00"), close_at="16:00", entry="mid", min_stop=1.0)
STATE = os.path.join(gb.DATA, "sb_state.json")
REPORT = os.path.join(gb.DATA, "sb_report.json")


def ny_offset(t):
    """Часова разлика на Ню Йорк (без tzdata): -4 ч от 2-рата неделя на март до 1-вата неделя на ноември."""
    d = datetime.fromtimestamp(t, tz=timezone.utc)
    y = d.year
    m = datetime(y, 3, 8, 7, tzinfo=timezone.utc)                # 2:00 EST = 7:00 UTC
    start = m + timedelta(days=(6 - m.weekday()) % 7)
    n = datetime(y, 11, 1, 6, tzinfo=timezone.utc)               # 2:00 EDT = 6:00 UTC
    end = n + timedelta(days=(6 - n.weekday()) % 7)
    return -4 if start <= d < end else -5


def ny(t):
    return datetime.fromtimestamp(t + ny_offset(t) * 3600, tz=timezone.utc)


def hm(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def by_day(bars):
    days = {}
    for b in bars:
        d = ny(b["t"])
        days.setdefault(d.date(), []).append((d.hour * 60 + d.minute, b))
    return days


def day_setup(day, p=P):
    """Връща setup за деня или None. day = [(минути от полунощ NY, бар)]."""
    r0, r1 = hm(p["ref"][0]), hm(p["ref"][1])
    w0, w1 = hm(p["window"][0]), hm(p["window"][1])
    ref = [b for m, b in day if r0 <= m < r1]
    if len(ref) < 6:
        return None
    hi, lo = max(b["h"] for b in ref), min(b["l"] for b in ref)
    win = [(m, b) for m, b in day if w0 <= m < w1]
    sweep = None
    for k, (m, b) in enumerate(win):
        if sweep is None:
            if b["l"] < lo and b["c"] > lo:
                sweep = (1, k, b["l"])
            elif b["h"] > hi and b["c"] < hi:
                sweep = (-1, k, b["h"])
            continue
        side, ks, ext = sweep
        ext = min(ext, b["l"]) if side > 0 else max(ext, b["h"])   # най-крайната точка след sweep-а
        sweep = (side, ks, ext)
        if k < ks + 2:
            continue
        b1 = win[k - 2][1]
        if side > 0 and b["l"] > b1["h"]:
            gap = (b1["h"], b["l"])
        elif side < 0 and b["h"] < b1["l"]:
            gap = (b["h"], b1["l"])
        else:
            continue
        entry = (gap[0] + gap[1]) / 2 if p["entry"] == "mid" else (gap[1] if side > 0 else gap[0])
        stop = ext
        target = hi if side > 0 else lo
        if abs(entry - stop) < p["min_stop"] or (target - entry) * side <= 0:
            return None
        return {"side": side, "hi": hi, "lo": lo, "sweep_t": win[ks][1]["t"], "fvg_t": b["t"], "gap": gap,
                "entry": entry, "stop": stop, "target": target, "after": k + 1, "win": win, "w1": w1}
    return None


def run_day(day, s, fx, p=P, cfg=gb.CFG):
    """Симулира деня след FVG: лимит до края на прозореца, после стоп/цел/затваряне в close_at.
    Връща (сделка | None, статус)."""
    side, entry, stop, target = s["side"], s["entry"], s["stop"], s["target"]
    fvg_t = s["fvg_t"]
    rest = [(m, b) for m, b in day if b["t"] > fvg_t]
    filled, k0 = False, None
    for k, (m, b) in enumerate(rest):
        if m >= s["w1"]:
            break
        if (b["l"] <= entry) if side > 0 else (b["h"] >= entry):
            filled, k0 = True, k
            break
    if not filled:
        return None, "no_fill" if rest and rest[-1][0] >= s["w1"] else "waiting"
    dist = abs(entry - stop)
    oz = cfg["risk_eur"] * fx / (dist + cfg["cost_per_oz"])
    close_m = hm(p["close_at"])
    ex = None
    for k in range(k0, len(rest)):
        m, b = rest[k]
        if m >= close_m:
            ex = (b["t"], b["o"], "16:00 NY")
            break
        hit_sl = (b["l"] <= stop) if side > 0 else (b["h"] >= stop)
        hit_tp = (b["h"] >= target) if side > 0 else (b["l"] <= target)
        if k == k0:                                    # в бара на входа: целта се брои само ако и затварянето е отвъд нея
            hit_tp = hit_tp and ((b["c"] >= target) if side > 0 else (b["c"] <= target))
        if hit_sl:
            ex = (b["t"], stop, "стоп")
            break
        if hit_tp:
            ex = (b["t"], target, "цел")
            break
    t = {"side": "BUY" if side > 0 else "SELL", "entry_t": rest[k0][1]["t"], "entry": round(entry, 2),
         "sl0": round(stop, 2), "tp": round(target, 2), "oz": round(oz, 2), "range": [round(s["lo"], 2), round(s["hi"], 2)],
         "gap": [round(s["gap"][0], 2), round(s["gap"][1], 2)], "sweep_t": s["sweep_t"], "fvg_t": fvg_t,
         "rr": round(abs(target - entry) / dist, 2)}
    if ex is None:
        return t, "open"
    t.update(exit_t=ex[0], exit=round(ex[1], 2), reason=ex[2],
             pnl=round(((ex[1] - entry) * side * oz - cfg["cost_per_oz"] * oz) / fx, 2))
    return t, "closed"


def backtest(bars, fx, p=P, cfg=gb.CFG):
    out = []
    for d, day in sorted(by_day(bars).items()):
        s = day_setup(day, p)
        if not s:
            continue
        t, stt = run_day(day, s, fx, p, cfg)
        if stt == "closed":
            t["day"] = str(d)
            out.append(t)
    return out


def run_step(cfg=gb.CFG, px=None, fx=None):
    """Жива демо сметка: всеки ден от старта се смята наново от 5-мин бари (без памет между дните)."""
    import wsb
    now = int(time.time())
    fx = fx or gb.eurusd()
    st = {"started": now}
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            st = json.load(f)
    else:
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(st, f)
    allb = wsb.fetch("1mo", "5m")
    bars = [b for b in allb if b["t"] + 300 <= now]               # само затворени свещи
    px = px or (allb[-1]["c"] if allb else None)
    start_day = ny(st["started"]).date()
    trades, open_t, today = [], None, None
    for d, day in sorted(by_day(bars).items()):
        if d < start_day:
            continue
        s = day_setup(day, P)
        info = {"day": str(d), "status": "no_setup"}
        if s:
            t, stt = run_day(day, s, fx, P, cfg)
            info.update(status=stt, side="BUY" if s["side"] > 0 else "SELL", entry=round(s["entry"], 2),
                        stop=round(s["stop"], 2), target=round(s["target"], 2), gap=[round(x, 2) for x in s["gap"]],
                        range=[round(s["lo"], 2), round(s["hi"], 2)], sweep_t=s["sweep_t"], fvg_t=s["fvg_t"])
            if stt == "closed":
                t["day"] = str(d)
                trades.append(t)
            elif stt == "open":
                side = 1 if t["side"] == "BUY" else -1
                t["float"] = round(((px - t["entry"]) * side * t["oz"] - cfg["cost_per_oz"] * t["oz"]) / fx, 2)
                open_t = t
        else:
            ref = [b for m, b in day if hm(P["ref"][0]) <= m < hm(P["ref"][1])]
            if ref:
                info["range"] = [round(min(b["l"] for b in ref), 2), round(max(b["h"] for b in ref), 2)]
        today = info
    hist = None
    hp = os.path.join(gb.DATA, "sb_history.json")
    if os.path.exists(hp):
        with open(hp, encoding="utf-8") as f:
            hist = json.load(f)
    cut = now - 6 * 86400
    return {"params": P, "started": st["started"], "trades": trades, "open": open_t, "today": today,
            "stats": gb.stats(trades, cfg["start_balance"]),
            "balance": round(cfg["start_balance"] + sum(t["pnl"] for t in trades), 2),
            "bars": [[b["t"], b["o"], b["h"], b["l"], b["c"]] for b in bars if b["t"] >= cut],
            "hist": hist, "ny_offset": ny_offset(now)}


def variants(bars, fx):
    rows = []
    for name, ref, win in (("10-11 NY (видеото)", ("08:30", "10:00"), ("10:00", "11:00")),
                           ("10-11, диапазон от 00:00", ("00:00", "10:00"), ("10:00", "11:00")),
                           ("3-4 сутринта NY (Лондон)", ("00:00", "03:00"), ("03:00", "04:00")),
                           ("14-15 NY", ("11:00", "14:00"), ("14:00", "15:00"))):
        for entry in ("mid", "edge"):
            q = dict(P, ref=ref, window=win, entry=entry)
            t = backtest(bars, fx, q)
            s = gb.stats(t, gb.CFG["start_balance"])
            rows.append((name, entry, s))
    return rows


def main():
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    import wsb
    fx = gb.eurusd()
    bars = wsb.fetch("60d", "5m")
    print(f"5-мин бари: {len(bars)}, от {gb.ts(bars[0]['t'])} до {gb.ts(bars[-1]['t'])} UTC")
    print(f"{'вариант':28} {'вход':5} {'сд.':>4} {'win%':>5} {'P&L €':>8} {'просадка':>8} {'PF':>5}")
    for name, entry, s in variants(bars, fx):
        print(f"{name:28} {entry:5} {s['n']:>4} {s['winrate']:>5} {s['pnl']:>+8.0f} {s['dd']:>8.0f} {str(s['pf']):>5}")
    t = backtest(bars, fx)
    for x in t:
        print(x["day"], x["side"], x["entry"], "->", x["exit"], x["reason"], x["rr"], "R", x["pnl"])


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "step":
        print(run_step())
    else:
        main()
