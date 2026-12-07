#!/usr/bin/env python3
"""
"Million Moves Algø v4.3" (TradingView индикатор) - сигналната логика, прехвърлена в Python, и бектест на злато.

От Pine кода:
  - Supertrend върху OPEN: чувствителност 2.5 (множител), ATR дължина 11 (променливата `factor`).
  - Buy  = close пресича НАД supertrend-а и close >= SMA(13).   Sell = пресича ПОД и close <= SMA(13).
  - "Smart Buy" = Buy, когато последните 2 затваряния са над EMA(200) (по тренда). "Smart Sell" = Sell, когато не са.
    Обикновените Buy/Sell са срещу EMA200.
  - Risk manager: стоп = low - 2.2 x ATR(14) за Buy (high + 2.2 x ATR за Sell) на сигналната свещ,
    TP1/TP2/TP3 = 1R/2R/3R от входа.
Бектест: вход на отварянето на следващата свещ, 1/3 се затваря на всяко TP, обратен сигнал затваря остатъка.
Риск €100 на сделка, $0.40/oz разходи.
"""
import json
import os
import sys
import time

import gold_bot as gb

P = dict(sens=2.5, atr_len=11, sma_len=13, ema_len=200, sl_atr=2.2, sl_atr_len=14, tps=(1, 2, 3),
         smart_only=False, be_after_tp1=False, max_bars=500)
STATE = os.path.join(gb.DATA, "mm_state.json")
REPORT = os.path.join(gb.DATA, "mm_report.json")


def rma(x, n):
    out, prev = [], None
    for i, v in enumerate(x):
        if v is None:
            out.append(None)
            continue
        if prev is None:
            window = [y for y in x[max(0, i - n + 1):i + 1] if y is not None]
            if len(window) < n:
                out.append(None)
                continue
            prev = sum(window) / n
        else:
            prev = (prev * (n - 1) + v) / n
        out.append(prev)
    return out


def atr(bars, n):
    tr = [None]
    for i in range(1, len(bars)):
        b, pc = bars[i], bars[i - 1]["c"]
        tr.append(max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc)))
    return rma(tr, n)


def sma(x, n):
    out, s = [], 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def ema(x, n):
    out, prev, k = [], None, 2 / (n + 1)
    for i, v in enumerate(x):
        if i < n - 1:
            out.append(None)
            continue
        prev = sum(x[:n]) / n if prev is None else v * k + prev * (1 - k)
        out.append(prev)
    return out


def supertrend(bars, factor, atr_len):
    """Точно по Pine функцията от индикатора (лентите са върху OPEN, сравнението с CLOSE)."""
    a = atr(bars, atr_len)
    st, dirs = [None] * len(bars), [None] * len(bars)
    up_prev = lo_prev = st_prev = None
    for i, b in enumerate(bars):
        if a[i] is None:
            continue
        up = b["o"] + factor * a[i]
        lo = b["o"] - factor * a[i]
        pc = bars[i - 1]["c"]
        if lo_prev is not None:
            lo = lo if (lo > lo_prev or pc < lo_prev) else lo_prev
            up = up if (up < up_prev or pc > up_prev) else up_prev
        if st_prev is None:
            d = 1 if a[i - 1] is None else (1 if b["c"] < lo else -1)
        elif st_prev == up_prev:
            d = -1 if b["c"] > up else 1
        else:
            d = 1 if b["c"] < lo else -1
        s = lo if d == -1 else up
        st[i], dirs[i] = s, d
        up_prev, lo_prev, st_prev = up, lo, s
    return st, dirs


def signals(bars, p=P):
    c = [b["c"] for b in bars]
    st, _ = supertrend(bars, p["sens"], p["atr_len"])
    s13, e200 = sma(c, p["sma_len"]), ema(c, p["ema_len"])
    a14 = atr(bars, p["sl_atr_len"])
    out = []
    for i in range(1, len(bars)):
        if None in (st[i], st[i - 1], s13[i], a14[i]):
            continue
        above = e200[i] is not None and e200[i - 1] is not None and c[i - 1] > e200[i - 1] and c[i] > e200[i]
        if c[i - 1] <= st[i - 1] and c[i] > st[i] and c[i] >= s13[i]:
            side, smart = 1, above
        elif c[i - 1] >= st[i - 1] and c[i] < st[i] and c[i] <= s13[i]:
            side, smart = -1, not above
        else:
            continue
        b = bars[i]
        stop = b["l"] - p["sl_atr"] * a14[i] if side > 0 else b["h"] + p["sl_atr"] * a14[i]
        out.append({"i": i, "side": side, "smart": smart, "close": c[i], "stop": stop})
    return out


def trade_from(bars, sigs, k, fx, p=P, cfg=gb.CFG, live_end=False):
    """Сделка от сигнал sigs[k]. Връща dict; exit_t=None ако още е отворена (live_end=True)."""
    s = sigs[k]
    i = s["i"] + 1
    if i >= len(bars):
        return None
    side, entry = s["side"], bars[i]["o"]
    R = (s["close"] - s["stop"]) * side                   # R по скрипта: от затварянето до стопа
    if R <= 0:
        return None
    sl = s["stop"]
    if (entry - sl) * side <= 0:
        return None
    tps = [s["close"] + side * m * R for m in p["tps"]]
    oz = cfg["risk_eur"] * fx / ((entry - sl) * side + cfg["cost_per_oz"])
    nxt = next((x["i"] for x in sigs[k + 1:] if x["side"] != side and (not p["smart_only"] or True)), None)
    left, got, hit, usd = 1.0, [], 0, 0.0
    exit_t = exit_px = reason = None
    for j in range(i, min(len(bars), i + p["max_bars"])):
        b = bars[j]
        o = b["o"] if j > i else entry
        if (b["l"] <= sl) if side > 0 else (b["h"] >= sl):
            px = min(sl, o) if side > 0 else max(sl, o)
            usd += (px - entry) * side * oz * left
            exit_t, exit_px, reason, left = b["t"], px, "стоп" if hit == 0 else f"стоп след TP{hit}", 0
            break
        while hit < len(tps) and ((b["h"] >= tps[hit]) if side > 0 else (b["l"] <= tps[hit])):
            part = 1 / len(tps)
            usd += (tps[hit] - entry) * side * oz * part
            left -= part
            hit += 1
            if hit == 1 and p["be_after_tp1"]:
                sl = entry
        if left <= 1e-9:
            exit_t, exit_px, reason = b["t"], tps[-1], "TP3"
            break
        if nxt is not None and j == nxt:                  # обратен сигнал -> затваря остатъка на close
            usd += (b["c"] - entry) * side * oz * left
            exit_t, exit_px, reason, left = b["t"], b["c"], f"обратен сигнал{f' (след TP{hit})' if hit else ''}", 0
            break
    if exit_t is None:
        if live_end:
            return {"open": True, "side": "BUY" if side > 0 else "SELL", "entry_t": bars[i]["t"], "entry": round(entry, 2),
                    "sl": round(sl, 2), "tps": [round(x, 2) for x in tps], "hit": hit, "oz": round(oz, 2), "left": left,
                    "realized_usd": usd, "smart": s["smart"], "sig_t": bars[s["i"]]["t"]}
        b = bars[min(len(bars), i + p["max_bars"]) - 1]
        usd += (b["c"] - entry) * side * oz * left
        exit_t, exit_px, reason = b["t"], b["c"], "край"
    usd -= cfg["cost_per_oz"] * oz
    return {"side": "BUY" if side > 0 else "SELL", "smart": s["smart"], "entry_t": bars[i]["t"], "exit_t": exit_t,
            "entry": round(entry, 2), "exit": round(exit_px, 2), "sl0": round(s["stop"], 2), "tps": [round(x, 2) for x in tps],
            "hit": hit, "oz": round(oz, 2), "reason": reason, "pnl": round(usd / fx, 2), "sig_t": bars[s["i"]]["t"]}


def backtest(bars, fx, p=P, cfg=gb.CFG):
    sigs = signals(bars, p)
    use = [k for k, s in enumerate(sigs) if s["smart"] or not p["smart_only"]]
    trades, busy_until = [], -1
    for k in use:
        if sigs[k]["i"] + 1 <= busy_until:
            continue
        t = trade_from(bars, sigs, k, fx, p, cfg)
        if t:
            trades.append(t)
            busy_until = next(j for j, b in enumerate(bars) if b["t"] == t["exit_t"])
    return trades


LIVE = dict(P, smart_only=True, be_after_tp1=True)      # най-добрият вариант на 1ч (2 г. и последната година на плюс)


def run_step(cfg=gb.CFG, px=None, fx=None):
    """Жива демо сметка на 1ч бари. Без памет: всички сигнали след старта се смятат наново от барите."""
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
    allb = wsb.fetch("60d", "60m")
    bars = [b for b in allb if b["t"] + 3600 <= now]
    px = px or (allb[-1]["c"] if allb else None)
    sigs = signals(bars, LIVE)
    trades, opn, busy = [], None, -1
    for k, s in enumerate(sigs):
        if not s["smart"] or bars[s["i"]]["t"] < st["started"] or s["i"] + 1 <= busy:
            continue
        t = trade_from(bars, sigs, k, fx, LIVE, cfg, live_end=True)
        if t is None:
            if s["i"] + 1 >= len(bars) and len(allb) > len(bars):      # следващата свещ тече: вход на нейния open
                b = allb[len(bars)]
                side = s["side"]
                R = (s["close"] - s["stop"]) * side
                oz = cfg["risk_eur"] * fx / ((b["o"] - s["stop"]) * side + cfg["cost_per_oz"]) if (b["o"] - s["stop"]) * side > 0 else 0
                if oz:
                    opn = {"open": True, "side": "BUY" if side > 0 else "SELL", "entry_t": b["t"], "entry": round(b["o"], 2),
                           "sl": round(s["stop"], 2), "tps": [round(s["close"] + side * m * R, 2) for m in LIVE["tps"]], "hit": 0,
                           "oz": round(oz, 2), "left": 1.0, "realized_usd": 0.0, "smart": True, "sig_t": bars[s["i"]]["t"]}
            continue
        if t.get("open"):
            opn = t
            break
        trades.append(t)
        busy = next(j for j, b in enumerate(bars) if b["t"] == t["exit_t"])
    if opn and px:
        side = 1 if opn["side"] == "BUY" else -1
        opn["float"] = round((opn["realized_usd"] + (px - opn["entry"]) * side * opn["oz"] * opn["left"] - cfg["cost_per_oz"] * opn["oz"]) / fx, 2)
    rep = None
    if os.path.exists(REPORT):
        with open(REPORT, encoding="utf-8") as f:
            rep = json.load(f)
    if not rep or now - rep.get("generated", 0) > 3600 or "periods" not in rep:
        try:
            hb = [b for b in wsb.fetch("730d", "60m") if b["t"] + 3600 <= now]
            ht = backtest(hb, fx, LIVE)
            per = {}
            for name, days in (("Последната седмица", 7), ("Последния месец", 30), ("Последните 3 месеца", 91),
                               ("Последните 6 месеца", 182), ("Последната година", 365), ("2 години", 730)):
                tt = [t for t in ht if t["entry_t"] >= now - days * 86400]
                s_ = gb.stats(tt, cfg["start_balance"])
                s_["per_month"] = round(len(tt) / (days / 30.4), 1)
                g = [b for b in hb if b["t"] >= now - days * 86400]
                s_["gold_pct"] = round(100 * (hb[-1]["c"] / g[0]["o"] - 1), 1) if g else 0
                per[name] = s_
            allv = backtest(hb, fx, P)
            rep = {"generated": now, "trades": ht, "stats": gb.stats(ht, cfg["start_balance"]), "periods": per,
                   "all_signals": gb.stats(allv, cfg["start_balance"]), "from": hb[0]["t"], "to": hb[-1]["t"]}
            with open(REPORT, "w", encoding="utf-8") as f:
                json.dump(rep, f, ensure_ascii=False)
        except Exception as e:
            print("MM бектест: грешка", e)
    recent = [{"t": bars[s["i"]]["t"], "side": s["side"], "smart": s["smart"]} for s in sigs if bars[s["i"]]["t"] >= now - 30 * 86400]
    c = [b["c"] for b in bars]
    st_line, _ = supertrend(bars, LIVE["sens"], LIVE["atr_len"])
    e200 = ema(c, 200)
    cut = len(bars) - 24 * 30
    return {"params": LIVE, "started": st["started"], "trades": trades, "open": opn,
            "stats": gb.stats(trades, cfg["start_balance"]),
            "balance": round(cfg["start_balance"] + sum(t["pnl"] for t in trades), 2), "bt": rep, "signals": recent,
            "bars": [[b["t"], b["o"], b["h"], b["l"], b["c"]] for b in bars[cut:]],
            "st": [round(x, 2) if x else None for x in st_line[cut:]], "ema200": [round(x, 2) if x else None for x in e200[cut:]]}


def to_4h(bars):
    out = {}
    for b in bars:
        k = b["t"] - b["t"] % (4 * 3600)
        x = out.get(k)
        if x is None:
            out[k] = dict(b, t=k)
        else:
            x["h"], x["l"], x["c"] = max(x["h"], b["h"]), min(x["l"], b["l"]), b["c"]
    return [out[k] for k in sorted(out)]


def main():
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    import wsb
    fx = gb.eurusd()
    now = int(time.time())
    data = {"5m": wsb.fetch("60d", "5m"), "15m": wsb.fetch("60d", "15m"), "1h": wsb.fetch("730d", "60m")}
    data["4h"] = to_4h(data["1h"])
    rep = {"generated": now, "rows": []}
    print(f"{'ТФ':4} {'вариант':26} {'сд.':>4} {'/мес':>5} {'win%':>5} {'P&L €':>8} {'просадка':>8} {'PF':>5}")
    for tf, bars in data.items():
        bars = [b for b in bars if b["t"] + 300 <= now]
        days = (bars[-1]["t"] - bars[0]["t"]) / 86400
        for name, ov in (("всички сигнали", {}), ("само Smart (по EMA200)", dict(smart_only=True)),
                         ("всички, стоп на входа след TP1", dict(be_after_tp1=True)),
                         ("Smart, стоп на входа след TP1", dict(smart_only=True, be_after_tp1=True))):
            t = backtest(bars, fx, dict(P, **ov))
            s = gb.stats(t, gb.CFG["start_balance"])
            s["per_month"] = round(len(t) / (days / 30.4), 1)
            last_y = [x for x in t if x["entry_t"] >= now - 365 * 86400]
            rep["rows"].append({"tf": tf, "name": name, "days": round(days), "stats": s,
                                "last_year": gb.stats(last_y, gb.CFG["start_balance"]), "trades": t[-60:]})
            print(f"{tf:4} {name:26} {s['n']:>4} {s['per_month']:>5} {s['winrate']:>5} {s['pnl']:>+8.0f} {s['dd']:>8.0f} {str(s['pf']):>5}")
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False)


if __name__ == "__main__":
    if sys.argv[1:2] == ["step"]:
        r = run_step()
        print(r["balance"], r["open"], r["bt"] and r["bt"]["stats"])
    else:
        main()
