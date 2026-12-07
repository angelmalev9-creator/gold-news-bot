#!/usr/bin/env python3
"""
Стратегията на Chris Creamer (of_auction.py) с ИСТИНСКИ order flow: сделките на Binance XAUUSDT, всяка с
посока (купувач или продавач е ударил пазара). Средата, мястото, стопът и управлението са същите като в
of_auction.py. Разликата е в потвърждението, което тук е по обема, както го описва той:

  Поглъщане (свещ A, в зоната на отстъпка):
    - продавачите са агресивни на дъното: delta в долната третина на свещта е отрицателна и по-силна от
      обичайното (поне 4% от обема на свещта; това са горните ~25% от 5-мин свещите при отварянето на NY);
    - обемът е натрупан долу: POC на свещта е в долната половина;
    - въпреки това свещта затваря бича (усилието на продавачите е без резултат, доминацията се обръща);
    - има участие: обемът на свещта е поне колкото медианата за последните 24 часа.
  Втори неуспех (свещ B, до 3 свещи след A):
    - свещта се връща надолу (тества дъното), но спира по-високо от A;
    - купувачите поемат: положителна delta на свещта, поне един дисбаланс 400% на ask, свещта затваря бича.
    (Първият ми вариант искаше и отрицателна delta в долната третина на B. За цяла година не даде нито
    една сделка, затова е показан отделно като "по-строго".)
  Вход при отварянето на следващата свещ. Стоп под дъното на A.

Профилите (стойността) са по истински обем (volume profile), не по време.
Пазарът на Binance работи 24/7, затова свещите от петък 17:00 до неделя 18:00 NY не се ползват.

  python of_flow.py backtest DIR    # тест върху DIR/of_*.json.gz (от binance_of.py; архивът е от 11.12.2025), пише data/ofb_year.json
  python of_flow.py                 # една стъпка на живо (дневните файлове на Binance, един ден закъснение)
"""
import bisect
import glob
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone

import gold_bot as gb
import binance_of as bo
from of_auction import manage, ny_ts, tday, periods, months, VIDEO as OA_VIDEO
from pa_choch import swings, agg
from silver_bullet import ny_offset

STEP = bo.STEP
CACHE = os.path.join(gb.DATA, "ofb")                 # обработени дни (5-мин свещи с footprint), последните ~40 дни
STATE = os.path.join(gb.DATA, "ofb_state.json")
YEAR = os.path.join(gb.DATA, "ofb_year.json")
REPORT = os.path.join(gb.DATA, "ofb_report.json")
KEEP_DAYS = 40

VIDEO = dict(OA_VIDEO, flow=True, absorb=0.04, poc_low=0.5, part=1.0, imb=4.0, imb_min=0.02, need_imb=True, b_dl=False)
SHOW = [("С истински order flow: поглъщане долу, после по-високо дъно, купувачите поемат (delta > 0) с дисбаланс 400%", VIDEO),
        ("По-строго: и при втория тест продавачите пак натискат долу (отрицателна delta в долната третина)", dict(VIDEO, b_dl=True)),
        ("По-слабо поглъщане: продавачите долу поне 2% от обема на свещта (вместо 4%)", dict(VIDEO, absorb=0.02)),
        ("Без изискването за дисбаланс 400%", dict(VIDEO, need_imb=False)),
        ("Само по формата на свещите (без delta), за сравнение", dict(VIDEO, flow=False))]
LIVE = VIDEO


# ------------------------------------------------------------------ данни
def ny(t):
    return datetime.fromtimestamp(t + ny_offset(t) * 3600, tz=timezone.utc)


def market_open(t):
    """Златото на CME не търгува от петък 17:00 до неделя 18:00 NY."""
    d = ny(t)
    wd, m = d.weekday(), d.hour * 60 + d.minute
    return not (wd == 5 or (wd == 4 and m >= 17 * 60) or (wd == 6 and m < 18 * 60))


def mirror_bar(b):
    lo, arr = b["fp"]
    n = len(arr)
    return {"t": b["t"], "o": -b["o"], "h": -b["l"], "l": -b["h"], "c": -b["c"], "v": b["v"], "d": -b["d"],
            "fp": [-lo - n, [[a[1], a[0]] for a in reversed(arr)]]}


def vprofile(bars):
    acc = {}
    for b in bars:
        lo, arr = b["fp"]
        for i, a in enumerate(arr):
            acc[lo + i] = acc.get(lo + i, 0.0) + a[0] + a[1]
    lo, hi = min(acc), max(acc)
    cnt = [acc.get(i, 0.0) for i in range(lo, hi + 1)]
    n = len(cnt)
    p = max(range(n), key=lambda i: cnt[i])
    tot, va, a, z = sum(cnt), cnt[p], p, p
    while va < 0.7 * tot:
        up = cnt[z + 1] if z + 1 < n else -1
        dn = cnt[a - 1] if a > 0 else -1
        if up >= dn:
            z += 1
            va += up
        else:
            a -= 1
            va += dn
    return {"poc": (lo + p + 0.5) * STEP, "val": (lo + a) * STEP, "vah": (lo + z + 1) * STEP}


def mprof(p):
    return {"poc": -p["poc"], "val": -p["vah"], "vah": -p["val"]}


def feat(b, P):
    """Признаци на свещта от footprint: delta в долната третина, POC, дисбаланси на ask."""
    lo, arr = b["fp"]
    rng = max(b["h"] - b["l"], 1e-9)
    third = b["l"] + rng / 3
    dl = sum(a[1] - a[0] for i, a in enumerate(arr) if (lo + i + 0.5) * STEP <= third)
    vols = [a[0] + a[1] for a in arr]
    pi = max(range(len(arr)), key=vols.__getitem__)
    poc = (lo + pi + 0.5) * STEP
    qmin = P["imb_min"] * b["v"]
    imb = sum(1 for i in range(1, len(arr)) if arr[i][1] >= qmin and arr[i][1] >= P["imb"] * max(arr[i - 1][0], 1e-9))
    return {"dl": dl, "poc_pos": (poc - b["l"]) / rng, "imb": imb}


class Ctx:
    def __init__(self, bars):
        bars = [b for b in bars if market_open(b["t"])]
        self.bars, self.T = bars, [b["t"] for b in bars]
        self.neg = [mirror_bar(b) for b in bars]
        days = {}
        for b in bars:
            days.setdefault(tday(b["t"]), []).append(b)
        self.days = sorted(days)
        self.prof = {d: vprofile(v) for d, v in days.items() if len(v) >= 60}
        h1 = agg(bars, 3600)
        self.h1T = [x["t"] + 3600 for x in h1]
        _, self.h1st = swings(h1, 3)

    def h1(self, t):
        i = bisect.bisect_right(self.h1T, t) - 1
        return self.h1st[i] if i >= 0 else 0


# ------------------------------------------------------------------ един ден (огледално на of_auction.day_run, с order flow)
def day_run(C, di, P, fx, last_t=None):
    d = C.days[di]
    note = {"day": d.isoformat(), "status": "no_env"}
    prev = [x for x in C.days[max(0, di - 6):di] if x in C.prof][-2:]
    if len(prev) < 2 or d.weekday() >= 5:
        return [], note
    p1, p2 = C.prof[prev[1]], C.prof[prev[0]]
    o_t, w_t, c_t = ny_ts(d, P["win"][0]), ny_ts(d, P["win"][1]), ny_ts(d, "16:00")
    if P["env"] == "strict":
        up = p1["poc"] > p2["poc"] and p1["val"] > p2["val"] and p1["vah"] > p2["vah"]
        dn = p1["poc"] < p2["poc"] and p1["val"] < p2["val"] and p1["vah"] < p2["vah"]
    else:
        up, dn = p1["poc"] > p2["poc"], p1["poc"] < p2["poc"]
    h = C.h1(o_t)
    if P["env"] in ("both", "strict"):
        up, dn = up and h == 1, dn and h == -1
    side = 1 if up else -1 if dn else 0
    note.update(env=side, poc=round(p1["poc"], 2), val=round(p1["val"], 2), vah=round(p1["vah"], 2), h1=h, open_t=o_t)
    if not side:
        return [], note
    T = C.T
    s, w, z = bisect.bisect_left(T, o_t), bisect.bisect_left(T, w_t), bisect.bisect_left(T, c_t) - 1
    if s >= len(T) or T[s] >= w_t:
        note["status"] = "wait_open"
        return [], note
    a0 = bisect.bisect_left(T, ny_ts(d, "09:30") - 15 * 3600 - 30 * 60)
    ov = C.bars[a0:s]
    if len(ov) < 60:
        return [], note
    ref = vprofile(ov)
    note.update(ov_poc=round(ref["poc"], 2), ov_val=round(ref["val"], 2), ov_vah=round(ref["vah"], 2))
    vv = sorted(b["v"] for b in C.bars[max(0, s - 288):s])
    med = vv[len(vv) // 2] if vv else 0
    B = C.bars if side == 1 else C.neg
    pr = ref if side == 1 else mprof(ref)
    note["status"] = "wait"
    trades, losses, j, dead_h, A, zone = [], 0, s, None, None, None
    while j < min(w, len(T)) and len(trades) < P["max_tr"] and losses < P["max_loss"]:
        a = bisect.bisect_left(T, o_t - P["leg_h"] * 3600)
        if j - a < 12:
            j += 1
            continue
        k = max(range(a, j), key=lambda x: B[x]["h"])
        H = B[k]["h"]
        a2 = bisect.bisect_left(T, T[k] - P["leg_l"] * 3600)
        L = min(B[x]["l"] for x in range(a2, k + 1))
        f1, f2 = P["fib"]
        z705, z886 = H - f1 * (H - L), H - f2 * (H - L)
        zone = (round(abs(z705), 2), round(abs(z886), 2), round(abs(H), 2), round(abs(L), 2))
        ok = (H - L) >= P["min_leg"] * abs(B[j]["c"]) and (not P["va_out"] or z705 < pr["val"]) and dead_h != H
        b = B[j]
        if ok and b["c"] < z886:
            dead_h, A = H, None
            note["status"] = "below_886"
            j += 1
            continue
        if not ok:
            if note["status"] == "wait":
                note["status"] = "no_location" if (H - L) >= P["min_leg"] * abs(b["c"]) else "small_leg"
            A = None
            j += 1
            continue
        rng = b["h"] - b["l"]
        bull = b["c"] > b["o"]
        f = feat(b, P) if rng > 0 else None
        if A is not None and j - A <= P["b_max"]:
            a_ = B[A]
            if b["c"] < a_["l"]:
                A = None
            else:
                second = b["l"] > a_["l"] and b["l"] < b["o"] and bull
                if second and P["flow"]:
                    second = (f is not None and (f["dl"] < 0 or not P["b_dl"]) and b["d"] > 0
                              and (f["imb"] >= 1 or not P["need_imb"]))
                if second and j + 1 < len(B) and T[j + 1] <= c_t:
                    e = B[j + 1]["o"]
                    stop = a_["l"] - 0.0001 * abs(e)
                    R = e - stop
                    tp = H if P["tgt"] == "swing" else e + P["tgt"] * R
                    note["status"] = "signal"
                    if R > 0 and tp - e >= P["min_rr"] * R:
                        tr, x = manage(B, T, j + 1, e, stop, tp, R, pr["val"], z, P, fx, side, last_t, c_t)
                        tr.update(absorb_t=T[A], zone=list(zone), a_delta_low=round(abs(feat(a_, P)["dl"]), 1))
                        trades.append(tr)
                        if tr["pnl"] < 0:
                            losses += 1
                        A = None
                        j = x + 1
                        continue
                    A = None
        elif A is not None:
            A = None
        if A is None and rng > 0 and b["l"] <= z705 and bull:
            if P["flow"]:
                if f["dl"] < 0 and -f["dl"] >= P["absorb"] * b["v"] and f["poc_pos"] <= P["poc_low"] and b["v"] >= P["part"] * med:
                    A = j
                    note["status"] = "absorb"
            elif (min(b["o"], b["c"]) - b["l"]) >= P["wick"] * rng:
                A = j
                note["status"] = "absorb"
        j += 1
    note["zone"] = list(zone) if zone else None
    if trades:
        note["status"] = "trade"
    elif note["status"] in ("wait", "absorb", "signal") and T[min(z, len(T) - 1)] >= w_t:
        note["status"] = "no_signal"
    return trades, note


def run(bars, P, fx, last_t=None, ctx=None):
    C = ctx or Ctx(bars)
    trades, notes = [], []
    for di, d in enumerate(C.days):
        if d.weekday() >= 5:
            continue
        tr, n = day_run(C, di, P, fx, last_t)
        trades += tr
        notes.append(n)
    return trades, notes, C


def report(bars, fx, keep, src):
    C = Ctx(bars)
    t1 = C.T[-1]
    var = []
    for name, P in SHOW:
        tr, notes, _ = run(bars, P, fx, ctx=C)
        tr = [t for t in tr if not t["open"] and t["entry_t"] >= t1 - keep * 86400]
        per = periods(tr, t1, 10000.0)
        if keep < 100:
            per = {k: v for k, v in per.items() if k == "Последния месец"}
        st = {}
        for n in notes:
            st[n["status"]] = st.get(n["status"], 0) + 1
        var.append({"name": name, "params": P, "periods": per, "months": months(tr), "days": st,
                    "trades": tr[-150:] if P is VIDEO else []})
        print(f"{name[:58]:58} " + " | ".join(f"{k[:12]} {p['n']:>3} сд {p['winrate']:>5}% {p['pnl']:>9} PF {p['pf']}" for k, p in per.items()))
        print("   дни:", st)
    k0 = bisect.bisect_left(C.T, t1 - keep * 86400)
    return {"generated": int(time.time()), "from": C.T[k0], "to": t1, "source": src,
            "gold_pct": round(100 * (C.bars[-1]["c"] / C.bars[k0]["o"] - 1), 1), "variants": var}


def load_dir(path):
    bars = []
    for f in sorted(glob.glob(os.path.join(path, "of_*.json.gz"))):
        bars += bo.load(f)
    bars.sort(key=lambda b: b["t"])
    out = []
    for b in bars:                                   # месечният и дневният файл може да се застъпват
        if not out or b["t"] > out[-1]["t"]:
            out.append(b)
    return out


def backtest(path, fx=None):
    bars = load_dir(path)
    rep = report(bars, fx or gb.eurusd(), 400, "Binance XAUUSDT, всички сделки с посока")
    with open(YEAR, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False)
    for t in rep["variants"][0]["trades"]:
        print("   ", gb.ts(t["entry_t"]), t["side"], t["entry"], "->", t["exit"], t["reason"], t["r"], t["pnl"])
    print("месеци:", rep["variants"][0]["months"])
    return rep


def split_days(bars, out_dir, last_n=KEEP_DAYS):
    """Записва последните last_n UTC дни като отделни файлове за кеша на бота."""
    os.makedirs(out_dir, exist_ok=True)
    by = {}
    for b in bars:
        by.setdefault(time.strftime("%Y-%m-%d", time.gmtime(b["t"])), []).append(b)
    for k in sorted(by)[-last_n:]:
        bo.save(by[k], os.path.join(out_dir, f"of_{k}.json.gz"))


# ------------------------------------------------------------------ на живо (дневните файлове, един ден закъснение)
def refresh_cache(max_new=3):
    """Сваля липсващите дни (най-много max_new на стъпка) и трие по-старите от KEEP_DAYS."""
    os.makedirs(CACHE, exist_ok=True)
    have = {os.path.basename(f)[3:13] for f in glob.glob(os.path.join(CACHE, "of_*.json.gz"))}
    today = datetime.now(timezone.utc).date()
    want = [(today - timedelta(days=i)).isoformat() for i in range(KEEP_DAYS, 0, -1)]
    new = tried = 0
    for k in want:
        if k in have:
            continue
        if tried > max_new:                           # ограничено време на стъпка
            break
        tried += 1
        raw = bo.download("daily", k, tries=2)
        if raw is None:
            continue                                  # файлът още не е публикуван
        bo.save(bo.bars_from_rows(bo.rows_from_zip(raw)), os.path.join(CACHE, f"of_{k}.json.gz"))
        new += 1
    for f in glob.glob(os.path.join(CACHE, "of_*.json.gz")):
        if os.path.basename(f)[3:13] < want[0]:
            os.remove(f)
    return new


def run_step(cfg=gb.CFG, px=None, fx=None):
    now = int(time.time())
    fx = fx or gb.eurusd()
    st = {"started": now}
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            st = json.load(f)
    else:
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(st, f)
    new = 0
    try:
        new = refresh_cache()
    except Exception as e:
        print("ofb кеш грешка", e)
    bars = load_dir(CACHE)
    if not bars:
        return None
    allt, notes, C = run(bars, LIVE, fx)
    live = [t for t in allt if t["entry_t"] >= st["started"] and not t["open"]]
    rep = None
    if os.path.exists(REPORT):
        with open(REPORT, encoding="utf-8") as f:
            rep = json.load(f)
    if new or not rep:
        rep = report(bars, fx, 30, "Binance XAUUSDT")
        with open(REPORT, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False)
    yr = None
    if os.path.exists(YEAR):
        with open(YEAR, encoding="utf-8") as f:
            yr = json.load(f)
    end = C.T[-1]                                      # дните, чиято сесия вече е в данните (един ден закъснение)
    notes = [n for n in notes if ny_ts(date.fromisoformat(n["day"]), "09:30") <= end]
    last = notes[-1] if notes else None
    cut = (last.get("open_t") if last and last.get("open_t") else C.T[-1]) - 20 * 3600
    k0 = bisect.bisect_left(C.T, cut)
    k1 = bisect.bisect_left(C.T, cut + 28 * 3600)
    sel = C.bars[k0:k1]
    fps = {}
    for b in sel:                                      # footprint само за свещите в прозореца на последния ден
        if last and last.get("open_t") and last["open_t"] - 1800 <= b["t"] < last["open_t"] + 3 * 3600:
            f = feat(b, LIVE)
            fps[b["t"]] = {"d": round(b["d"], 1), "dl": round(f["dl"], 1), "imb": f["imb"], "v": round(b["v"], 1)}
    return {"params": LIVE, "started": st["started"], "trades": live,
            "stats": gb.stats(live, cfg["start_balance"]),
            "balance": round(cfg["start_balance"] + sum(t["pnl"] for t in live), 2), "bt": rep, "year": yr,
            "data_to": C.T[-1] + 300, "recent": [t for t in allt if not t["open"] and t["entry_t"] >= cut],
            "days": notes[-10:], "today": last, "flow": fps,
            "bars": [[b["t"], round(b["o"], 2), round(b["h"], 2), round(b["l"], 2), round(b["c"], 2), round(b["d"], 1)] for b in sel]}


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) > 2 and sys.argv[1] == "backtest":
        backtest(sys.argv[2])
    elif len(sys.argv) > 3 and sys.argv[1] == "split":
        split_days(load_dir(sys.argv[2]), sys.argv[3])
    else:
        r = run_step()
        print(r["balance"], r["today"])
        print([(d["day"], d["status"], d.get("env")) for d in r["days"]])
