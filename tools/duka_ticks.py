#!/usr/bin/env python3
"""Тикове (bid/ask) от Dukascopy около всяка червена новина за USD -> 1-сек свещи (за теста на снайпера).
Секунда: [s, първи ask, първи bid, мин bid, макс bid, мин ask, макс ask, последен bid, последен ask]
  python tools/duka_ticks.py SYMBOL   -> data/snipe/duka_SYMBOL.json.gz
Пуска се в GitHub Actions (.github/workflows/snipe.yml)."""
import gzip, json, lzma, os, struct, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ff_news
SCALE = {"EURUSD": 1e5, "USA500IDXUSD": 1e3, "XAUUSD": 1e3}
URL = "https://datafeed.dukascopy.com/datafeed/{s}/{y}/{m:02d}/{d:02d}/{h:02d}h_ticks.bi5"


def hour(sym, h0):
    g = time.gmtime(h0)
    url = URL.format(s=sym, y=g.tm_year, m=g.tm_mon - 1, d=g.tm_mday, h=g.tm_hour)
    for k in range(4):
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=20).read()
            break
        except Exception as e:
            if "404" in str(e):
                return []
            time.sleep(3 * (k + 1))
    else:
        return None
    if not raw:
        return []
    r = lzma.decompress(raw)
    sc = SCALE[sym]
    return [(h0 * 1000 + ms, ask / sc, bid / sc) for ms, ask, bid, _, _ in
            (struct.unpack(">3i2f", r[i * 20:i * 20 + 20]) for i in range(len(r) // 20))]


def event(sym, t):
    hs = [((t - 600) // 3600 + k) * 3600 for k in range(3)]
    ticks = []
    for h0 in hs:
        if h0 >= t + 3600:
            break
        x = hour(sym, h0)
        if x is None:
            return None
        ticks += x
    sec, cur = [], None
    for ms, a, b in ticks:
        s = ms // 1000
        if s < t - 600 or s >= t + 3600:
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
    sym = sys.argv[1]
    ev = ff_news.load()["events"]
    times = sorted({e["t"] for e in ev if e["cur"] == "USD" and e["impact"] == "high" and e.get("actual") and e["t"] >= 1765497600})
    res = {}
    t0 = time.time()
    deadline = t0 + 25 * 60                         # запазва каквото е свалило до 25 мин
    with ThreadPoolExecutor(8) as ex:
        for n, (t, sec) in enumerate(zip(times, ex.map(lambda t: event(sym, t) if time.time() < deadline else None, times))):
            if sec:
                res[str(t)] = [[s[0]] + [round(v, 6) for v in s[1:]] for s in sec]
            if n % 10 == 0:
                print(sym, n, "/", len(times), round(time.time() - t0), "s", flush=True)
    os.makedirs("data/snipe", exist_ok=True)
    with gzip.open(f"data/snipe/duka_{sym}.json.gz", "wt") as f:
        json.dump(res, f, separators=(",", ":"))
    print(sym, "events", len(res), "of", len(times), "secs", sum(len(v) for v in res.values()))
