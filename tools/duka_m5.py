#!/usr/bin/env python3
"""5-минутни свещи (bid) от Dukascopy за теста на скалпера.
  python tools/duka_m5.py get SYMBOL START END SHARD NSHARDS  -> part_SYMBOL_SHARD.json.gz   (START/END: ГГГГ-ММ-ДД)
  python tools/duka_m5.py merge data/scalp файлове...         -> data/scalp/SYMBOL.csv.gz
Редовете са [t, o, h, l, c]. Ден без отговор остава в списъка missing и се вижда в лога."""
import calendar, collections, glob, gzip, json, lzma, os, struct, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

URL = "https://datafeed.dukascopy.com/datafeed/{s}/{y}/{m:02d}/{d:02d}/BID_candles_min_1.bi5"
UA = {"User-Agent": "gold-news-bot demo (github.com/angelmalev9-creator/gold-news-bot)"}
SCALE = {"XAUUSD": 1e3, "USATECHIDXUSD": 1e3, "USDJPY": 1e3, "USA500IDXUSD": 1e3, "DEUIDXEUR": 1e3}
END = [0]


def day(sym, d0):
    g = time.gmtime(d0)
    url = URL.format(s=sym, y=g.tm_year, m=g.tm_mon - 1, d=g.tm_mday)
    for k in range(9):
        if time.time() > END[0]:
            return None
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25).read()
            break
        except Exception as e:
            if "404" in str(e):
                return []
            time.sleep(min(60, 3 * 1.7 ** k))
    else:
        return None
    if not raw:
        return []
    r, q, out = lzma.decompress(raw), SCALE.get(sym, 1e5), {}
    for i in range(len(r) // 24):
        s, o, c, lo, hi, v = struct.unpack(">5if", r[i * 24:i * 24 + 24])
        if v <= 0:
            continue
        t = (d0 + s) // 300 * 300
        b = out.get(t)
        if b is None:
            out[t] = [t, o / q, hi / q, lo / q, c / q]
        else:
            b[2], b[3], b[4] = max(b[2], hi / q), min(b[3], lo / q), c / q
    return [out[t] for t in sorted(out)]


def get(sym, a, b, shard, n):
    END[0] = time.time() + 45 * 60
    a, b = (calendar.timegm(time.strptime(x, "%Y-%m-%d")) for x in (a, b))
    days = [d for d in range(a, b, 86400) if time.gmtime(d).tm_wday != 5][shard::n]
    rows, miss = [], []
    with ThreadPoolExecutor(3) as ex:
        for d, r in zip(days, ex.map(lambda d: day(sym, d), days)):
            if r is None:
                miss.append(time.strftime("%Y-%m-%d", time.gmtime(d)))
            else:
                rows += r
    with gzip.open(f"part_{sym}_{shard}.json.gz", "wt") as f:
        json.dump(dict(sym=sym, rows=rows, missing=miss), f, separators=(",", ":"))
    print(sym, shard, "days", len(days), "bars", len(rows), "missing", len(miss), miss[:20])


def merge(out, files):
    os.makedirs(out, exist_ok=True)
    R, M = collections.defaultdict(dict), collections.defaultdict(list)
    for p in glob.glob(out + "/*.csv.gz"):
        for line in gzip.open(p, "rt"):
            x = line.split(",")
            R[os.path.basename(p)[:-7]][int(x[0])] = [float(v) for v in x[1:]]
    for p in files:
        d = json.load(gzip.open(p))
        M[d["sym"]] += d["missing"]
        for r in d["rows"]:
            R[d["sym"]][r[0]] = r[1:]
    for s, v in R.items():
        with gzip.open(f"{out}/{s}.csv.gz", "wt") as f:
            for t in sorted(v):
                f.write(",".join([str(t)] + [f"{x:.6g}" if x < 1000 else f"{x:.2f}" for x in v[t]]) + "\n")
        print(s, len(v), "bars", "missing", len(M[s]))
    json.dump(M, open(out + "/missing.json", "w"))


if __name__ == "__main__":
    if sys.argv[1] == "get":
        get(sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]), int(sys.argv[6]))
    else:
        merge(sys.argv[2], sys.argv[3:])
