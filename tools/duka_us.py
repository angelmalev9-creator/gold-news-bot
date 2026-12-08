#!/usr/bin/env python3
"""Тикове (bid/ask) от Dukascopy за USD/JPY, злато и S&P 500 около същите американски новини, на които стреля снайперът.
  python tools/duka_us.py USDJPY SHARD NSHARDS -> data/snipe/us/USDJPY_SHARD.json.gz
Секунда: [s, първи ask, първи bid, мин bid, макс bid, мин ask, макс ask, последен bid, последен ask], от -60 до +1000 сек."""
import gzip, json, lzma, os, struct, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ff_news, eu_sniper as eu
URL = "https://datafeed.dukascopy.com/datafeed/{s}/{y}/{m:02d}/{d:02d}/{h:02d}h_ticks.bi5"
UA = {"User-Agent": "gold-news-bot demo (github.com/angelmalev9-creator/gold-news-bot)"}
SCALE = {"USDJPY": 1e3, "XAUUSD": 1e3, "USA500IDXUSD": 1e3, "XAGUSD": 1e3, "USATECHIDXUSD": 1e3}
_cache = {}


def hour(sym, h0):
    if h0 in _cache:
        return _cache[h0]
    g = time.gmtime(h0)
    url = URL.format(s=sym, y=g.tm_year, m=g.tm_mon - 1, d=g.tm_mday, h=g.tm_hour)
    out, k0 = None, SCALE.get(sym, 1e5)
    for k in range(4):
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20).read()
            r = lzma.decompress(raw) if raw else b""
            out = [(h0 * 1000 + ms, ask / k0, bid / k0) for ms, ask, bid, _, _ in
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
    sym, shard, n = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    now = time.time()
    times = sorted(T for T in eu.groups(ff_news.load()["events"], "live") if T < now - 7200)
    mine = times[shard::n]
    print(sym, "shard", shard, ":", len(mine), "of", len(times), flush=True)
    res, t0 = {}, time.time()
    deadline = t0 + 22 * 60
    with ThreadPoolExecutor(4) as ex:
        for k, (t, sec) in enumerate(zip(mine, ex.map(lambda t: event(sym, t) if time.time() < deadline else None, mine))):
            if sec:
                res[str(t)] = [[s[0]] + [round(v, 6) for v in s[1:]] for s in sec]
            if k % 5 == 0:
                print(k, "/", len(mine), round(time.time() - t0), "s", (sec or [[0, 0, 0]])[0][1:3], flush=True)
    os.makedirs("data/snipe/us", exist_ok=True)
    with gzip.open(f"data/snipe/us/{sym}_{shard}.json.gz", "wt") as f:
        json.dump(res, f, separators=(",", ":"))
    print(sym, "shard", shard, "events", len(res), "of", len(mine))
