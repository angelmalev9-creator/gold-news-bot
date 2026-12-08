#!/usr/bin/env python3
"""
„Time Machine“ за златото, по идеята на day-trader-skill (Jake Schincariol, видеото в TikTok): преди вход
пуска същата сделка 10 000 пъти върху възможни продължения на цената и брои колко пъти първо се стига
целта, колко пъти първо стопа и колко пъти нищо от двете в рамките на хоризонта.

Как се правят повторенията (нашата версия, написана наново за златото):
  - пулът е 5-мин свещите от последните 60 дни, подредени по време от деня (UTC, 288 слота);
  - за всяка следваща 5-мин свещ се взима случайна минала свещ от същото време на деня (+-2 свещи)
    и движението ѝ (отваряне, връх, дъно, затваряне спрямо предишното затваряне) се прилага към текущата цена;
  - във всяка свещ първо се проверява стопът, после целта (свещ, която пипа и двете, се брои за стоп);
  - хоризонтът е 24 часа.
Това е симулация от собствените скорошни свещи на златото, не прогноза. Новини могат да направят това,
което последните 60 дни не са правили.
"""
import bisect
import random

SLOT = 300
SLOTS = 86400 // SLOT


def build_pool(bars5):
    """Пул по време на деня: за всяка свещ (o, h, l, c) като отношение към предишното затваряне."""
    pool = [[] for _ in range(SLOTS)]
    for k in range(1, len(bars5)):
        p, b = bars5[k - 1], bars5[k]
        if b["t"] - p["t"] != SLOT or p["c"] <= 0:
            continue                                   # пропуск в данните (почивка, уикенд)
        c0 = p["c"]
        pool[(b["t"] % 86400) // SLOT].append((b["o"] / c0, b["h"] / c0, b["l"] / c0, b["c"] / c0))
    return pool


def replay(pool, t0, price, side, stop, target, replays=10000, horizon=288, window=2, seed=19):
    """t0: началото на първата 5-мин свещ след входа. Връща вероятностите и средния резултат в R."""
    rnd = random.Random(seed)
    s0 = (t0 % 86400) // SLOT
    slots = []
    for i in range(horizon):
        cand = []
        for j in range(-window, window + 1):
            cand += pool[(s0 + i + j) % SLOTS]
        slots.append(cand)
    if any(not c for c in slots[:12]):
        return None
    risk = abs(price - stop)
    hit_t = hit_s = 0
    end_r = 0.0
    for _ in range(replays):
        c = price
        res = None
        for i in range(horizon):
            cand = slots[i]
            if not cand:
                continue
            o, h, l, cl = cand[rnd.randrange(len(cand))]
            hi, lo = c * h, c * l
            if (lo <= stop) if side > 0 else (hi >= stop):
                res = "s"
                break
            if (hi >= target) if side > 0 else (lo <= target):
                res = "t"
                break
            c = c * cl
        if res == "t":
            hit_t += 1
        elif res == "s":
            hit_s += 1
        else:
            end_r += (c - price) * side / risk
    n = replays
    rr = abs(target - price) / risk
    exp_r = (hit_t * rr - hit_s + end_r) / n
    return {"replays": n, "horizon_h": round(horizon * SLOT / 3600, 1), "p_target": round(hit_t / n, 4),
            "p_stop": round(hit_s / n, 4), "p_open": round((n - hit_t - hit_s) / n, 4), "exp_r": round(exp_r, 3),
            "breakeven": round(1 / (1 + rr), 3)}


def pool_before(bars5, T5, t, days=60):
    """Пулът от 60-те дни преди t (за бектеста, без да гледа напред)."""
    a, z = bisect.bisect_left(T5, t - days * 86400), bisect.bisect_left(T5, t)
    return build_pool(bars5[a:z])
