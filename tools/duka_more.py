#!/usr/bin/env python3
"""Още тикове на EUR/USD от Dukascopy: всички новини за USD (червени и средни) и за EUR, които липсват
в data/snipe/duka_EURUSD.json.gz. Пуска се на части в GitHub Actions (.github/workflows/snipe_more.yml).
  python tools/duka_more.py SHARD NSHARDS  -> data/snipe/more/EURUSD_SHARD.json.gz
Секунда: [s, първи ask, първи bid, мин bid, макс bid, мин ask, макс ask, последен bid, последен ask]"""
import gzip, json, os, sys, time
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ff_news
from duka_ticks import hour

SYM = "EURUSD"
_cache = {}


def hour_c(h0):
    if h0 not in _cache:
        _cache[h0] = hour(SYM, h0)
    return _cache[h0]


def event(t):
    ticks = []
    for h0 in range((t - 120) // 3600 * 3600, (t + 1200) // 3600 * 3600 + 1, 3600):
        x = hour_c(h0)
        if x is None:
            return None
        ticks += x
    sec, cur = [], None
    for ms, a, b in ticks:
        s = ms // 1000
        if s < t - 120 or s >= t + 1200:
            continue
        if cur is None or cur[0] != s:
            if cur:
                sec.append(cur)
            cur = [s, a, b, b, b, a, a, b, a]
        cur[3] = min(cur[3], b); cur[4] = max(cur[4], b); cur[5] = min(cur[5], a); cur[6] = max(cur[6], a); cur[7] = b; cur[8] = a
    if cur:
        sec.append(cur)
    return sec


if __name__ == "__main__":
    shard, n = int(sys.argv[1]), int(sys.argv[2])
    have = set()
    with gzip.open("data/snipe/duka_EURUSD.json.gz", "rt") as f:
        have = {int(k) for k, v in json.load(f).items() if v}
    now = time.time()
    times = sorted({e["t"] for e in ff_news.load()["events"]
                    if e["cur"] in ("USD", "EUR") and e["impact"] in ("high", "medium") and e.get("actual")
                    and 1765497600 <= e["t"] < now - 7200 and e["t"] not in have})
    mine = times[shard::n]
    print("shard", shard, "of", n, ":", len(mine), "of", len(times), "news times", flush=True)
    res, t0 = {}, time.time()
    deadline = t0 + 22 * 60
    with ThreadPoolExecutor(6) as ex:
        for k, (t, sec) in enumerate(zip(mine, ex.map(lambda t: event(t) if time.time() < deadline else None, mine))):
            if sec:
                res[str(t)] = [[s[0]] + [round(v, 6) for v in s[1:]] for s in sec]
            if k % 5 == 0:
                print(k, "/", len(mine), round(time.time() - t0), "s", flush=True)
    os.makedirs("data/snipe/more", exist_ok=True)
    with gzip.open(f"data/snipe/more/EURUSD_{shard}.json.gz", "wt") as f:
        json.dump(res, f, separators=(",", ":"))
    print("shard", shard, "events", len(res), "of", len(mine))
