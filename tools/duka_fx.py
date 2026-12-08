#!/usr/bin/env python3
"""Тикове (bid/ask) от Dukascopy около силните и средните новини на друга валута, за теста на снайпера.
  python tools/duka_fx.py GBPUSD GBP SHARD NSHARDS -> data/snipe/fx/GBPUSD_SHARD.json.gz
Секунда: [s, първи ask, първи bid, мин bid, макс bid, мин ask, макс ask, последен bid, последен ask], от -60 до +1000 сек."""
import gzip, json, lzma, os, struct, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ff_news
URL = "https://datafeed.dukascopy.com/datafeed/{s}/{y}/{m:02d}/{d:02d}/{h:02d}h_ticks.bi5"
UA = {"User-Agent": "gold-news-bot demo (github.com/angelmalev9-creator/gold-news-bot)"}
_cache = {}


def hour(sym, h0):
    if h0 in _cache:
        return _cache[h0]
    g = time.gmtime(h0)
    url = URL.format(s=sym, y=g.tm_year, m=g.tm_mon - 1, d=g.tm_mday, h=g.tm_hour)
    out = None
    for k in range(4):
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20).read()
            r = lzma.decompress(raw) if raw else b""
            out = [(h0 * 1000 + ms, ask / 1e5, bid / 1e5) for ms, ask, bid, _, _ in
                   (struct.unpack(">3i2f", r[i * 20:i * 20 + 20]) for i in range(len(r) // 20))]
            break
        except Exception as e:
            if "404" in str(e):
                out = []
                break
            time.sleep(3 * (k + 1))
    _cache[h0] = out
    return out


def event(sym, t):
    ticks = []
    for h0 in range((t - 60) // 3600 * 3600, (t + 1000) // 3600 * 3600 + 1, 3600):
        x = hour(sym, h0)
        if x is None:
            return None
        ticks += x
    sec, cur = [], None
    for ms, a, b in ticks:
        s = ms // 1000
        if s < t - 60 or s >= t + 1000:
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
    sym, ccy, shard, n = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    now = time.time()
    times = sorted({e["t"] for e in ff_news.load()["events"] if e["cur"] == ccy and e["impact"] in ("high", "medium")
                    and e.get("actual") and 1765497600 <= e["t"] < now - 7200})
    mine = times[shard::n]
    print(sym, ccy, "shard", shard, ":", len(mine), "of", len(times), flush=True)
    res, t0 = {}, time.time()
    deadline = t0 + 22 * 60
    with ThreadPoolExecutor(6) as ex:
        for k, (t, sec) in enumerate(zip(mine, ex.map(lambda t: event(sym, t) if time.time() < deadline else None, mine))):
            if sec:
                res[str(t)] = [[s[0]] + [round(v, 6) for v in s[1:]] for s in sec]
            if k % 5 == 0:
                print(k, "/", len(mine), round(time.time() - t0), "s", flush=True)
    os.makedirs("data/snipe/fx", exist_ok=True)
    with gzip.open(f"data/snipe/fx/{sym}_{shard}.json.gz", "wt") as f:
        json.dump(res, f, separators=(",", ":"))
    print(sym, "shard", shard, "events", len(res), "of", len(mine))
