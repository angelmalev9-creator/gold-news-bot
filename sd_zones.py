#!/usr/bin/env python3
"""
Стратегията на Claudia (PropFirmTrader, „5-Minute Gold Trading Strategy“): зони на търсене/предлагане
на 30 мин + потвърждение на 5 мин. Правилата от видеото, превърнати в код (описани за покупка,
продажбата е огледална):

  Модел 1 (основен, „продължение на тренда“)
   1. На 30 мин цената е във възходящ тренд: поредица от пробити върхове и задържани дъна (поне 2).
   2. Order block зона на търсене от едно от по-високите дъна (последната червена свещ в дъното на рамото).
   3. След като зоната е създадена, свещ ЗАТВАРЯ над предишния връх (пробив с тяло, не с фитил).
   4. Цената се връща в зоната спокойно, не рязко, и по пътя взема ликвидност:
      дъна от консолидация над зоната или отваряне (дневно/Лондон/Ню Йорк/седмично/месечно).
   5. На 5 мин, след докосване на зоната: поредица от 2 пробити върха (смяна на характера),
      без затваряне под зоната. Вход по пазара при втория пробив.
   6. Стоп под зоната/реакционното дъно + малък буфер. Цел 1:2 (или предишният връх).
      Ако сделката не тръгне до ~4 часа, се затваря.
  Модел 3 („30-мин поглъщаща свещ“): след бича поглъщаща 30-мин свещ се чака връщане в нейното тяло
      и същото 5-мин потвърждение. Ако цената затвори под отварянето на свещта, сделка няма.
  Контролен тест: вход направо при докосване на 30-мин зона, без 5-мин потвърждение
      (тя казва, че така печели само ~20%).

Пазарът е 5-мин XAUUSD от Dukascopy (m5_cache.py); 30-мин и 4-ч свещи се сглобяват от тях.
  python sd_zones.py        # честен тест: първата половина избира настройките, втората проверява
"""
import json
import os
import sys
import time

import gold_bot as gb
import strategy_lab as L
from million_moves import atr
from silver_bullet import ny_offset

_MEMO = {}


# ------------------------------------------------------------------ помощни
def agg(b5, sec):
    """5-мин -> по-голям период. Връща (свещи, avail): avail[k] = 5-мин индекс, след чието затваряне свещ k е готова."""
    out, last = [], []
    for j, b in enumerate(b5):
        k = b["t"] - b["t"] % sec
        if not out or out[-1]["t"] != k:
            out.append({"t": k, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"]})
            last.append(j)
        else:
            x = out[-1]
            x["h"], x["l"], x["c"] = max(x["h"], b["h"]), min(x["l"], b["l"]), b["c"]
            last[-1] = j
    avail = [m if b5[m]["t"] == out[k]["t"] + sec - 300 else min(m + 1, len(b5) - 1) for k, m in enumerate(last)]
    return out, avail


def neg(bars):
    """Огледален пазар: продажбите стават покупки."""
    return [{"t": b["t"], "o": -b["o"], "h": -b["l"], "l": -b["h"], "c": -b["c"]} for b in bars]


def structure(htf, k=2):
    """Пробиви на структурата (затваряне над последния потвърден връх / под последното дъно).
    Връща списък събития за покупка: n (свещта на пробива), cnt (поредни бичи пробиви), origin (индекс на дъното на рамото),
    hl (дъното е по-високо от предишното), и trend[n] = +1/-1/0 след всяка свещ."""
    piv = L.pivots(htf, k)
    ev, trend = [], [0] * len(htf)
    p, sh, sl, cnt, last_bull, last_bear, prev_origin_low, tr = 0, None, None, 0, -1, -1, None, 0
    for n in range(len(htf)):
        while p < len(piv) and piv[p][0] < n:
            _, i, px, typ = piv[p]
            p += 1
            if typ == "H" and i > last_bull:
                sh = (i, px)
            elif typ == "L" and i > last_bear:
                sl = (i, px)
        c = htf[n]["c"]
        if sh and c > sh[1]:
            cnt = cnt + 1 if tr >= 0 else 1
            tr = 1
            o = min(range(sh[0], n + 1), key=lambda x: htf[x]["l"])
            hl = prev_origin_low is not None and htf[o]["l"] > prev_origin_low
            ev.append({"n": n, "cnt": cnt, "origin": o, "hl": hl, "broken": sh[1]})
            prev_origin_low = htf[o]["l"]
            sh, last_bull = None, n
        elif sl and c < sl[1]:
            tr, cnt, prev_origin_low = -1, 0, None
            sl, last_bear = None, n
        trend[n] = tr
    return ev, trend


def opens(b5):
    """За всеки 5-мин бар: последните отваряния (дневно 18:00 NY, Лондон 03:00 NY, Ню Йорк 08:00 NY, седмично, месечно)."""
    out, cur = [], {}
    prev_day = prev_mon = None
    for j, b in enumerate(b5):
        t = b["t"]
        lt = t + ny_offset(t) * 3600
        hm = (lt // 60) % 1440
        wd = (lt // 86400 + 3) % 7                      # 0 = понеделник
        if hm == 18 * 60 or (prev_day is not None and (lt - 6 * 3600) // 86400 != prev_day):
            cur["day"] = b["o"]
            if wd == 6:
                cur["week"] = b["o"]
        prev_day = (lt - 6 * 3600) // 86400              # търговският ден започва в 18:00 NY
        if hm == 3 * 60:
            cur["london"] = b["o"]
        if hm == 8 * 60:
            cur["ny"] = b["o"]
        mon = time.gmtime(lt).tm_mon
        if mon != prev_mon:
            cur["month"] = b["o"]
            prev_mon = mon
        out.append(tuple(cur.values()))
    return out


def prep(b5):
    key = (id(b5), len(b5))
    if key not in _MEMO:
        _MEMO.clear()
        sides = {}
        for side, bars in ((1, b5), (-1, neg(b5))):
            d = {"b": bars, "A": atr(bars, 14), "piv5": L.pivots(bars, 2), "opens": opens(bars), "htf": {}}
            for tf in (15, 30, 60, 240):
                h, av = agg(bars, tf * 60)
                d["htf"][tf] = (h, av, atr(h, 14)) + structure(h)
            sides[side] = d
        _MEMO[key] = sides
    return _MEMO[key]


# ------------------------------------------------------------------ двигател (само покупки; продажбите - през огледалния пазар)
def zones_bos(d, tf, need=2, max_h=1.0):
    h, av, A, ev, _ = d["htf"][tf]
    out = []
    for e in ev:
        if e["cnt"] < need or not e["hl"] or A[e["n"]] is None:
            continue
        o = e["origin"]
        ob = next((x for x in range(min(o + 1, e["n"]), max(o - 3, 0), -1) if h[x]["c"] < h[x]["o"]), o)
        bot = h[o]["l"]
        top = min(h[ob]["h"], bot + max_h * A[e["n"]])
        out.append({"j": av[e["n"]], "bot": bot, "top": top, "tap": top, "life": 48 * 3600, "atr": A[e["n"]]})
    return out


def zones_engulf(d, tf, min_body=0.5):
    h, av, A, _, _ = d["htf"][tf]
    out = []
    for n in range(1, len(h)):
        a, b = h[n - 1], h[n]
        if A[n] is None or not (b["c"] > b["o"] and a["c"] < a["o"] and b["c"] >= a["o"] and b["o"] <= a["c"]):
            continue
        if b["c"] - b["o"] < min_body * A[n]:
            continue
        out.append({"j": av[n], "bot": b["o"], "top": b["c"], "tap": (b["o"] + b["c"]) / 2, "life": 12 * 3600, "atr": A[n]})
    return out


def run(d, zones, conf=2, liq="any", tgt="2r", align=0, ret_min=6, wait=72, hold=48, buf=0.0005, max_stop=3.0, log=None):
    b, A, piv, op = d["b"], d["A"], d["piv5"], d["opens"]

    def end(z, j, why):
        if log is not None:
            log.append({"from": b[z["j"]]["t"], "to": b[j]["t"], "bot": z["bot"], "top": z["top"], "end": why,
                        "tap": b[z["tap_j"]]["t"] if z.get("tap_j") is not None else None})

    _, av4, _, _, tr4 = d["htf"][240]
    t4 = [0] * len(b)
    k = 0
    for j in range(len(b)):
        while k + 1 < len(av4) and av4[k + 1] <= j:
            k += 1
        t4[j] = tr4[k] if av4[k] <= j else 0
    sigs = []
    zi, z, pi = 0, None, 0
    lows5 = []                                          # потвърдени 5-мин дъна (индекс, цена)
    highs5 = []
    for j in range(len(b)):
        while pi < len(piv) and piv[pi][0] <= j:
            (lows5 if piv[pi][3] == "L" else highs5).append((piv[pi][1], piv[pi][2]))
            pi += 1
        while zi < len(zones) and zones[zi]["j"] < j:
            nz = dict(zones[zi], ext=b[zones[zi]["j"]]["h"], ext_j=zones[zi]["j"], tap_j=None)
            zi += 1
            if z is None or z.get("tap_j") is None:      # нова зона заменя чакащата
                if z is not None:
                    end(z, j, "нова зона")
                z = nz
        if z is None:
            continue
        x = b[j]
        bf = buf * abs(x["c"])
        if x["t"] - b[z["j"]]["t"] > z["life"] or x["c"] < z["bot"] - bf:
            end(z, j, "изтече" if x["c"] >= z["bot"] - bf else "пробита")
            z = None
            continue
        if z["tap_j"] is None:
            if x["h"] > z["ext"]:
                z["ext"], z["ext_j"] = x["h"], j
            if x["l"] <= z["tap"]:
                if j - z["ext_j"] < ret_min:            # рязко връщане - стой настрана
                    end(z, j, "рязко връщане")
                    z = None
                    continue
                ok_r = any(i > z["j"] and p > z["top"] for i, p in lows5[-30:])
                lv = op[j]
                ok_p = any(z["bot"] <= v <= z["top"] + max(z["top"] - z["bot"], 0.5 * z["atr"]) for v in lv)
                ok = {"none": True, "range": ok_r, "poi": ok_p, "any": ok_r or ok_p}[liq]
                if not ok or (align and t4[j] != 1):
                    end(z, j, "без ликвидност" if not ok else "срещу 4ч")
                    z = None
                    continue
                z.update(tap_j=j, low=x["l"], cnt=0, ref=None, last_brk=j - 12)
                if conf == 0:                            # контролен тест: вход направо от зоната
                    sigs.append({"i": j, "side": 1, "stop": z["bot"] - bf, "tp_r": 2.0, "max_bars": hold})
                    end(z, j, "вход")
                    z = None
                continue
            continue
        # след докосване: чакаме поредица пробити 5-мин върхове
        if j - z["tap_j"] > wait:
            end(z, j, "без потвърждение")
            z = None
            continue
        if x["l"] < z["low"]:
            z["low"] = x["l"]
            z["cnt"] = 0                                 # ново дъно - поредицата започва отначало
        z["ref"] = highs5[-1][1] if highs5 and highs5[-1][0] > z["last_brk"] else None   # последният по-нисък връх
        if z["ref"] is not None and x["c"] > z["ref"]:
            z["cnt"] += 1
            z["last_brk"], z["ref"] = j, None
            if z["cnt"] >= conf:
                stop = min(z["low"], z["bot"]) - bf          # стоп под зоната / реакционното дъно + няколко пункта
                dist = x["c"] - stop
                if dist > max_stop * z["atr"]:               # входът е избягал твърде далеч от дъното - пропуска
                    end(z, j, "твърде далеч")
                    z = None
                    continue
                if A[j] and dist < 0.5 * A[j]:
                    stop = x["c"] - 0.5 * A[j]
                s = {"i": j, "side": 1, "stop": stop, "max_bars": hold}
                if tgt == "ext" and z["ext"] - x["c"] >= 1.0 * (x["c"] - stop):
                    s["tp"] = z["ext"]
                else:
                    s["tp_r"] = {"2r": 2.0, "3r": 3.0, "ext": 2.0, "1.5r": 1.5}[tgt]
                sigs.append(s)
                end(z, j, "вход")
                z = None
    if z is not None and b:
        end(z, len(b) - 1, "активна")
    return sigs


def both(bars, maker, log=None, **kw):
    P = prep(bars)
    out = []
    for side in (1, -1):
        d = P[side]
        lg = [] if log is not None else None
        for s in run(d, maker(d), log=lg, **kw):
            s = dict(s, side=side)
            if side < 0:
                s["stop"] = -s["stop"]
                if "tp" in s:
                    s["tp"] = -s["tp"]
            out.append(s)
        for z in lg or []:
            log.append(dict(z, side=side, bot=z["bot"] if side > 0 else -z["top"], top=z["top"] if side > 0 else -z["bot"]))
    return sorted(out, key=lambda s: s["i"])


# ------------------------------------------------------------------ семейства за лабораторията
def s_zone(bars, X, tf=30, conf=2, liq="any", tgt="2r", align=0, hold=48):
    return both(bars, lambda d: zones_bos(d, tf), conf=conf, liq=liq, tgt=tgt, align=align, hold=hold)


def s_engulf(bars, X, tf=30, conf=2, align=0, tgt="2r", hold=48):
    return both(bars, lambda d: zones_engulf(d, tf), conf=conf, liq="none", tgt=tgt, align=align, hold=hold)


def s_zone_raw(bars, X, tf=30, liq="any"):
    return both(bars, lambda d: zones_bos(d, tf), conf=0, liq=liq)


FAMILIES = {
    "Claudia: 30-мин зона + 5-мин потвърждение": (s_zone, [dict(tf=tf, conf=c, liq=lq, tgt=tg, align=al, hold=hd)
                                                          for tf in (15, 30, 60) for c in (1, 2) for lq in ("any", "none")
                                                          for tg in ("2r", "ext") for al in (0, 1) for hd in (48, 144)]),
    "Claudia: 30-мин поглъщаща свещ + 5-мин потвърждение": (s_engulf, [dict(tf=tf, conf=c, align=al, tgt=tg, hold=hd)
                                                                     for tf in (15, 30, 60) for c in (1, 2) for al in (0, 1) for tg in ("2r", "1.5r") for hd in (48, 144)]),
    "Контрола: вход от зоната без 5-мин потвърждение": (s_zone_raw, [dict(tf=tf, liq=lq) for tf in (15, 30, 60) for lq in ("any", "none")]),
}


def lockout(trades, max_losses=3):
    """Тя спира след ~3 загуби в деня (lockout)."""
    out, cnt = [], {}
    for t in sorted(trades, key=lambda t: t["entry_t"]):
        dkey = (t["entry_t"] + ny_offset(t["entry_t"]) * 3600 - 18 * 3600) // 86400
        if cnt.get(dkey, 0) >= max_losses:
            continue
        out.append(t)
        if t["pnl"] < 0:
            cnt[dkey] = cnt.get(dkey, 0) + 1
    return out


# ------------------------------------------------------------------ демо сметка на живо
STATE = os.path.join(gb.DATA, "sdz_state.json")
REPORT = os.path.join(gb.DATA, "sdz_report.json")
LIVE = dict(tf=30, conf=2, liq="any", tgt="2r", align=0, hold=48)      # както във видеото
SHOW = [("Модел 1: 30-мин зона + 5-мин потвърждение (както във видеото)", s_zone, LIVE),
        ("Модел 1, само по посоката на 4-часовия тренд", s_zone, dict(LIVE, align=1)),
        ("Модел 3: 30-мин поглъщаща свещ + 5-мин потвърждение", s_engulf, dict(tf=30, conf=2, align=0, tgt="2r", hold=48)),
        ("Контрола: вход от 30-мин зона без 5-мин потвърждение", s_zone_raw, dict(tf=30, liq="any"))]


def run_step(cfg=gb.CFG, px=None, fx=None):
    """Отделна демо сметка на 5-мин бари (GC=F, Yahoo). Без памет: сделките след старта се смятат наново."""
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
    allb = wsb.fetch("60d", "5m")
    bars = [b for b in allb if b["t"] + 300 <= now]
    px = px or bars[-1]["c"]
    X = L.ctx(bars)
    zlog = []
    sigs = both(bars, lambda d: zones_bos(d, LIVE["tf"]), log=zlog, conf=LIVE["conf"], liq=LIVE["liq"],
                tgt=LIVE["tgt"], align=LIVE["align"], hold=LIVE["hold"])
    allt = lockout(L.simulate(bars, sigs, X["A"], fx))
    live = [t for t in allt if t["entry_t"] >= st["started"]]
    done = [t for t in live if not t["open"]]
    opn = next((t for t in live if t["open"]), None)
    if opn:
        side = 1 if opn["side"] == "BUY" else -1
        opn["float"] = round(((px - opn["entry"]) * side * opn["oz"] - L.COST * opn["oz"]) / fx, 2)
    rep = None
    if os.path.exists(REPORT):
        with open(REPORT, encoding="utf-8") as f:
            rep = json.load(f)
    if not rep or now - rep.get("generated", 0) > 3600 or "variants" not in rep:
        var = []
        for name, fn, prm in SHOW:
            tr = lockout(L.simulate(bars, fn(bars, X, **prm), X["A"], fx))
            tr = [t for t in tr if not t["open"]]
            per = {}
            for pn, days in (("Последната седмица", 7), ("Последните 2 седмици", 14), ("Последния месец", 30), ("Всичките ~60 дни", 61)):
                tt = [t for t in tr if t["entry_t"] >= now - days * 86400]
                per[pn] = dict(gb.stats(tt, cfg["start_balance"]), per_month=round(len(tt) / (days / 30.4), 1))
            var.append({"name": name, "params": prm, "periods": per, "trades": tr[-80:] if fn is s_zone and prm is LIVE else []})
        rep = {"generated": now, "from": bars[0]["t"], "to": bars[-1]["t"], "variants": var,
               "gold_pct": round(100 * (bars[-1]["c"] / bars[0]["o"] - 1), 1)}
        with open(REPORT, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False)
    cut = now - 3 * 86400
    cb = [b for b in bars if b["t"] >= cut]
    return {"params": LIVE, "started": st["started"], "trades": done, "open": opn,
            "stats": gb.stats(done, cfg["start_balance"]),
            "balance": round(cfg["start_balance"] + sum(t["pnl"] for t in done), 2), "bt": rep,
            "zones": [z for z in zlog if z["to"] >= cut][-40:],
            "bt_trades": [t for t in allt if t["entry_t"] >= cut and not t["open"]],
            "bars": [[b["t"], round(b["o"], 2), round(b["h"], 2), round(b["l"], 2), round(b["c"], 2)] for b in cb]}


def main():
    import m5_cache
    src = "Dukascopy 5 мин"
    bars = m5_cache.load()
    if len(bars) < 20000:
        import wsb
        bars, src = wsb.fetch("60d", "5m"), "Yahoo GC=F 5 мин (60 дни)"
    fx = gb.eurusd()
    t0, t1 = bars[0]["t"], bars[-1]["t"]
    split = t0 + (t1 - t0) // 2
    print(f"{src}: {len(bars)} бара, {gb.ts(t0)} .. {gb.ts(t1)}, граница {gb.ts(split)}", flush=True)
    rows = L.run_lab(bars, FAMILIES, fx, split)
    for r in rows:
        r.pop("trades_oos", None)
    X = L.ctx(bars)
    best = rows[0]
    fn = FAMILIES[best["name"]][0]
    tr = lockout(L.simulate(bars, fn(bars, X, **best["params"]), X["A"], fx))
    ins = [t for t in tr if t["entry_t"] < split]
    oos = [t for t in tr if t["entry_t"] >= split]
    print("с lockout (3 загуби/ден):", gb.stats(ins, 10000), gb.stats(oos, 10000))
    rep = {"generated": int(time.time()), "source": src, "from": t0, "to": t1, "split": split, "rows": rows,
           "best": best["name"], "best_params": best["params"], "trades": tr[-300:],
           "lockout": {"is": gb.stats(ins, 10000), "oos": gb.stats(oos, 10000)}}
    with open(os.path.join(gb.DATA, "sdz_lab.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False)


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:2] == ["step"]:
        r = run_step()
        print(r["balance"], r["open"], len(r["zones"]), [(v["name"][:30], v["periods"]["Всичките ~60 дни"]["n"], v["periods"]["Всичките ~60 дни"]["pnl"], v["periods"]["Всичките ~60 дни"]["pf"]) for v in r["bt"]["variants"]])
    else:
        main()
