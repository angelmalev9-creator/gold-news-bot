#!/usr/bin/env python3
"""
Wick Sequence Breakout (WSB) - Python версия по правилата от видеото на AlgoTrade Pro,
и бектест на златото (GC=F от Yahoo).

Правила (реконструирани от настройките на 2:27-2:56 във видеото):
  - Свещ с "бичи фитил": долен фитил >= 45% от диапазона, горен <= 25%. "Мечи фитил": обратното.
  - Малки свещи (диапазон < 0.3 x ATR14) не се броят.
  - Формация: поне MIN_WICKS свещи с еднакъв тип фитил в последните WINDOW свещи -> кутия (high/low на тези свещи).
  - Обем в кутията: всяка свещ дели обема си на купувачи/продавачи според това къде затваря
    в диапазона си (затваряне при high = 100% купувачи).
  - Сигнал: свещ ЗАТВАРЯ извън кутията (до 100 бара), диапазонът ѝ >= 1.5 x средния за 20 свещи,
    и посоката съвпада със страната с повече обем. Иначе кутията се маха.
  - Вход на отварянето на следващата свещ. Стоп 2 x ATR14. 50% се затваря на 1R, стопът отива на вход,
    останалото с трейлинг на 1R от най-добрата цена. Риск €100, $0.40/oz разходи.

  python wsb.py                  # тест на 30m (60 дни) и 1h (2 години), със и без EMA200
"""
import json
import os
import sys
import bisect
import time
from datetime import datetime, timezone

import gold_bot as gb

# Настройки за 1ч злато (най-добрият вариант от теста за 2 години: прозорец 10, мин. 4 фитила, размер 1.0x)
P = dict(wick_dom=0.45, wick_max=0.25, small_atr=0.3, window=10, min_wicks=4, wait=100,
         size_mult=1.0, size_period=20, sl_atr=2.0, trail_r=1.0, max_bars=200)
STATE = os.path.join(gb.DATA, "wsb_state.json")
REPORT = os.path.join(gb.DATA, "wsb_report.json")


def fetch(rng, iv):
    d = gb.http_json(gb.YF_URL.format(sym="GC=F", rng=rng, iv=iv))["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(d["timestamp"]):
        o, h, l, c, v = q["open"][i], q["high"][i], q["low"][i], q["close"][i], q["volume"][i]
        if None in (o, h, l, c) or h <= l:
            continue
        out.append({"t": t, "o": o, "h": h, "l": l, "c": c, "v": v or 0})
    return out


def signals(bars, p=P):
    """Списък (индекс на пробивната свещ, посока, buy%, кутия)."""
    ind = gb.indicators(bars)
    atr, ema = ind["atr"], gb._ema([b["c"] for b in bars], 200)
    rng = [b["h"] - b["l"] for b in bars]
    kind = []
    for j, b in enumerate(bars):
        r = rng[j]
        if atr[j] is None or r < p["small_atr"] * atr[j]:
            kind.append(0)
            continue
        up = (b["h"] - max(b["o"], b["c"])) / r
        lo = (min(b["o"], b["c"]) - b["l"]) / r
        kind.append(1 if lo >= p["wick_dom"] and up <= p["wick_max"] else -1 if up >= p["wick_dom"] and lo <= p["wick_max"] else 0)
    out, box = [], None
    for j in range(p["window"], len(bars)):
        if box:
            hi, lo_, start, buy = box
            b = bars[j]
            avg = sum(rng[j - p["size_period"]:j]) / p["size_period"] if j >= p["size_period"] else None
            big = avg is not None and rng[j] >= p["size_mult"] * avg
            if b["c"] > hi or b["c"] < lo_:
                side = 1 if b["c"] > hi else -1
                if big and ((side > 0 and buy > 50) or (side < 0 and buy < 50)):
                    out.append({"i": j, "side": side, "buy": round(buy, 1), "box": (lo_, hi),
                                "ema_ok": ema[j] is not None and ((side > 0 and b["c"] > ema[j]) or (side < 0 and b["c"] < ema[j]))})
                    box = None
                    continue
                if not big:
                    pass                    # слаб пробив - кутията остава, чака силна свещ
                else:
                    box = None              # несъвпадащ обем -> кутията се маха
                    continue
            elif j - start > p["wait"]:
                box = None
        if box is None:
            w = range(j - p["window"] + 1, j + 1)
            for typ in (1, -1):
                if sum(1 for k in w if kind[k] == typ) >= p["min_wicks"]:
                    hi = max(bars[k]["h"] for k in w)
                    lo_ = min(bars[k]["l"] for k in w)
                    bv = sv = 0.0
                    for k in w:
                        b = bars[k]
                        share = (b["c"] - b["l"]) / (b["h"] - b["l"])
                        bv += b["v"] * share
                        sv += b["v"] * (1 - share)
                    buy = 100 * bv / (bv + sv) if bv + sv > 0 else 50
                    box = (hi, lo_, j, buy)
                    break
    return out, atr


def simulate_trade(bars, i, side, entry, dist, oz, p=P, cfg=gb.CFG):
    """Сделка от бар i (вход на open). Връща dict с exit_k/exit_px/reason, или exit_k=None ако
    още е отворена (тогава sl/half_done/realized описват текущото състояние)."""
    sl, half_done, peak, realized = entry - side * dist, False, entry, 0.0
    last = min(i + p["max_bars"], len(bars))
    for k in range(i, last):
        b = bars[k]
        o = b["o"] if k > i else entry
        if (b["l"] <= sl) if side > 0 else (b["h"] >= sl):
            px = min(sl, o) if side > 0 else max(sl, o)
            return dict(exit_k=k, exit_px=px, reason="трейлинг" if half_done else "стоп",
                        half_done=half_done, realized=realized, sl=sl)
        tp1 = entry + side * dist
        if not half_done and ((b["h"] >= tp1) if side > 0 else (b["l"] <= tp1)):
            realized += (tp1 - entry) * side * oz / 2
            half_done, sl = True, entry
        peak = max(peak, b["h"]) if side > 0 else min(peak, b["l"])
        if half_done:
            new = peak - side * p["trail_r"] * dist
            sl = max(sl, new) if side > 0 else min(sl, new)
    if last == i + p["max_bars"] and last <= len(bars):
        return dict(exit_k=last - 1, exit_px=bars[last - 1]["c"], reason="край (200 бара)",
                    half_done=half_done, realized=realized, sl=sl)
    return dict(exit_k=None, half_done=half_done, realized=realized, sl=sl)


def pnl_eur(r, entry, side, oz, exit_px, fx, cfg=gb.CFG):
    rest = oz / 2 if r["half_done"] else oz
    return (r["realized"] + (exit_px - entry) * side * rest - cfg["cost_per_oz"] * oz) / fx


def make(bars, s, i, atr, fx, p=P, cfg=gb.CFG):
    side, entry = s["side"], bars[i]["o"]
    dist = p["sl_atr"] * atr[s["i"]]
    oz = cfg["risk_eur"] * fx / (dist + cfg["cost_per_oz"])
    return side, entry, dist, oz


def backtest(bars, sigs, atr, fx, ema_filter=False, p=P, cfg=gb.CFG):
    trades, busy = [], -1
    for s in sigs:
        if ema_filter and not s["ema_ok"]:
            continue
        i = s["i"] + 1
        if i >= len(bars) or i <= busy or atr[s["i"]] is None:
            continue
        side, entry, dist, oz = make(bars, s, i, atr, fx, p, cfg)
        r = simulate_trade(bars, i, side, entry, dist, oz, p, cfg)
        if r["exit_k"] is None:                       # данните свършват - затваря на последния бар
            r.update(exit_k=len(bars) - 1, exit_px=bars[-1]["c"], reason="край на данните")
        k = r["exit_k"]
        trades.append({"entry_t": bars[i]["t"], "exit_t": bars[k]["t"], "side": "BUY" if side > 0 else "SELL",
                       "entry": round(entry, 2), "exit": round(r["exit_px"], 2), "reason": r["reason"],
                       "buy%": s["buy"], "oz": round(oz, 2), "sl0": round(entry - side * dist, 2),
                       "box": [round(s["box"][0], 2), round(s["box"][1], 2)], "sig_t": bars[s["i"]]["t"],
                       "half": r["half_done"], "pnl": round(pnl_eur(r, entry, side, oz, r["exit_px"], fx, cfg), 2)})
        busy = k
    return trades


def _load_state():
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    return None


def run_step(cfg=gb.CFG, px=None, fx=None):
    """Една проверка на живата WSB демо сметка (1ч бари). Връща данни за dashboard-а."""
    now = int(time.time())
    fx = fx or gb.eurusd()
    allbars = fetch("60d", "60m")
    bars = [b for b in allbars if b["t"] + 3600 <= now]         # само затворени свещи
    sigs, atr = signals(bars)
    st = _load_state()
    if st is None:                                              # първи старт: не търгува миналото
        st = {"balance": cfg["start_balance"], "started": now, "trades": [], "open": None, "signals": [],
              "last_sig_t": bars[sigs[-1]["i"]]["t"] if sigs else 0}
    starts = [b["t"] for b in allbars]
    px = px or (allbars[-1]["c"] if allbars else None)

    def manage():
        o = st["open"]
        if not o:
            return
        i = bisect.bisect_left(starts, o["entry_t"])
        if i >= len(allbars) or starts[i] != o["entry_t"]:
            return
        side = 1 if o["side"] == "BUY" else -1
        r = simulate_trade(bars, i, side, o["entry"], o["dist"], o["oz"])
        if r["exit_k"] is None:
            o["sl"], o["half"] = round(r["sl"], 2), r["half_done"]
            o["float"] = round(pnl_eur(r, o["entry"], side, o["oz"], px, fx, cfg), 2) if px else 0
            return
        t = dict(o, exit_t=bars[r["exit_k"]]["t"], exit=round(r["exit_px"], 2), reason=r["reason"],
                 half=r["half_done"], pnl=round(pnl_eur(r, o["entry"], side, o["oz"], r["exit_px"], fx, cfg), 2))
        t.pop("float", None)
        st["trades"].append(t)
        st["balance"] = round(st["balance"] + t["pnl"], 2)
        st["open"] = None
        print(f"WSB ЗАТВОРЕНА {t['side']} @ {t['exit']} ({t['reason']}) EUR {t['pnl']:+.2f}")

    manage()
    for s in sigs:
        t_sig = bars[s["i"]]["t"]
        if t_sig <= st["last_sig_t"]:
            continue
        i = s["i"] + 1
        if i >= len(allbars):                                   # следващата свещ още не е отворила
            break
        st["last_sig_t"] = t_sig
        rec = {"t": t_sig, "side": "BUY" if s["side"] > 0 else "SELL", "buy": s["buy"],
               "box": [round(s["box"][0], 2), round(s["box"][1], 2)]}
        if st["open"]:
            rec.update(status="skipped", note="вече има отворена WSB позиция")
        elif atr[s["i"]] is None:
            rec.update(status="skipped", note="няма ATR")
        else:
            side, entry, dist, oz = make(allbars, s, i, atr, fx)
            st["open"] = {"side": rec["side"], "entry_t": allbars[i]["t"], "entry": round(entry, 2), "dist": round(dist, 2),
                          "oz": round(oz, 2), "sl0": round(entry - side * dist, 2), "sl": round(entry - side * dist, 2),
                          "half": False, "buy%": s["buy"], "box": rec["box"], "sig_t": t_sig}
            rec.update(status="entered", entry=round(entry, 2), oz=round(oz, 2))
            print(f"WSB ОТВОРЕНА {rec['side']} {oz:.2f} oz @ {entry:.2f} (кутия {rec['box']}, купувачи {s['buy']}%)")
        st["signals"].append(rec)
        manage()
    st["signals"] = st["signals"][-40:]
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)

    rep = None
    if os.path.exists(REPORT):
        with open(REPORT, encoding="utf-8") as f:
            rep = json.load(f)
    if not rep or now - rep.get("generated", 0) > 3600 or rep.get("params") != P:
        try:
            hb = fetch("730d", "60m")
            hb = [b for b in hb if b["t"] + 3600 <= now]
            hs, ha = signals(hb)
            ht = backtest(hb, hs, ha, fx)
            per = {}
            for name, days in (("Последната седмица", 7), ("Последния месец", 30), ("Последните 3 месеца", 91),
                               ("Последните 6 месеца", 182), ("Последната година", 365), ("2 години", 730)):
                tt = [t for t in ht if t["entry_t"] >= now - days * 86400]
                s_ = gb.stats(tt, cfg["start_balance"])
                s_["per_month"] = round(len(tt) / (days / 30.4), 1)
                gold = [b for b in hb if b["t"] >= now - days * 86400]
                s_["gold_pct"] = round(100 * (hb[-1]["c"] / gold[0]["o"] - 1), 1) if gold else 0
                per[name] = s_
            rep = {"generated": now, "params": P, "from": hb[0]["t"], "to": hb[-1]["t"], "trades": ht,
                   "stats": gb.stats(ht, cfg["start_balance"]), "periods": per}
            with open(REPORT, "w", encoding="utf-8") as f:
                json.dump(rep, f, ensure_ascii=False)
        except Exception as e:
            print("WSB бектест: грешка", e)
    live_trades = st["trades"]
    return {"params": P, "started": st["started"], "balance": st["balance"], "open": st["open"],
            "trades": live_trades, "stats": gb.stats(live_trades, cfg["start_balance"]),
            "signals": st["signals"], "bt": rep,
            "bars": [[b["t"], b["o"], b["h"], b["l"], b["c"]] for b in bars[-24 * 30:]],
            "recent_sigs": [{"t": bars[s["i"]]["t"], "side": s["side"], "box": [round(s["box"][0], 2), round(s["box"][1], 2)],
                             "buy": s["buy"]} for s in sigs if bars[s["i"]]["t"] >= now - 40 * 86400]}


def news_agreement(bars, sigs, hours=4):
    """Колко от новинарските сигнали (обратно на новината) са съвпаднали с WSB пробив в същата посока
    до `hours` часа след новината."""
    news = sorted(gb.load_news().values(), key=lambda r: r["published"])
    starts = [b["t"] for b in bars]
    res = []
    for n, s, why in gb.signals_from(news, gb.CFG):
        side = 1 if s > 0 else -1
        j0 = bisect.bisect_right(starts, n["published"])
        hit = [x for x in sigs if j0 <= x["i"] and bars[x["i"]]["t"] <= n["published"] + hours * 3600]
        res.append((n, side, [x["side"] for x in hit]))
    return res


def main():
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    fx = gb.eurusd()
    report = {}
    print("Wick Sequence Breakout на злато (GC=F), риск €100, стоп 2xATR, 50% на 1R + трейлинг")
    print(f"{'таймфрейм':12} {'филтър':8} {'сделки':>6} {'/мес':>5} {'win%':>5} {'P&L €':>9} {'просадка':>9} {'PF':>5}")
    for rng, iv, days in (("60d", "30m", 60), ("730d", "60m", 730), ("60d", "15m", 60), ("60d", "5m", 60)):
        bars = fetch(rng, iv)
        sigs, atr = signals(bars)
        for ef in (False, True):
            t = backtest(bars, sigs, atr, fx, ema_filter=ef)
            s = gb.stats(t, gb.CFG["start_balance"])
            per_m = round(len(t) / (days / 30.4), 1)
            report[f"{iv}{'_ema' if ef else ''}"] = {"stats": s, "per_month": per_m, "trades": t[-50:]}
            print(f"{iv:12} {'EMA200' if ef else '-':8} {s['n']:>6} {per_m:>5} {s['winrate']:>5} {s['pnl']:>+9.0f} {s['dd']:>9.0f} {str(s['pf']):>5}")
        if iv == "30m":
            agree = news_agreement(bars, sigs)
            same = sum(1 for n, side, h in agree if side in h)
            opp = sum(1 for n, side, h in agree if h and side not in h)
            print(f"   новинарски сигнали (последната седмица): {len(agree)}, с WSB в същата посока до 4 ч: {same}, в обратната: {opp}")
            report["news_agreement"] = {"signals": len(agree), "same": same, "opposite": opp}
    with open(os.path.join(gb.DATA, "wsb_variants.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "step":
        r = run_step()
        print("WSB баланс", r["balance"], "| бектест", r["bt"] and r["bt"]["stats"])
    else:
        main()
