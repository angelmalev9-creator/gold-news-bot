#!/usr/bin/env python3
"""Сваля данните за двигателя (само stdlib, върви в GitHub Actions):

  python -m fx_engine.download prices [SYM]               # H1 bid+ask свещи от Dukascopy за 8-те инструмента
  python -m fx_engine.download macro                      # лихви (FRED/OECD), реални лихви, COT позиции (CFTC)
  python -m fx_engine.download recent                     # само последните дни (за paper стъпката на всеки час)

Цени: data/fx/{SYM}/{ГГГГ}.csv.gz (+ data/fx/recent/{SYM}.csv.gz), ред = t,bo,bh,bl,bc,ao,ac,v (t = unix начало на часа, UTC; v = тиков обем).
Месечните файлове BID/ASK_candles_hour_1 се теглят веднъж; текущият месец се сглобява от 1-мин свещи.
"""
import csv
import gzip
import io
import json
import lzma
import os
import struct
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import config as C

UA = {"User-Agent": "fx-research-engine (paper only)"}
BASE = "https://datafeed.dukascopy.com/datafeed/"


PAUSE = float(os.environ.get("FX_PAUSE", "0.25"))   # пауза между заявките (Dukascopy връща 503 при натиск)


def _get(url, tries=6):
    for k in range(tries):
        try:
            time.sleep(PAUSE)
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20).read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return b""
            time.sleep((20 if e.code in (429, 503) else 2) * (k + 1))
        except Exception:
            time.sleep(2 * (k + 1) ** 1.5)
    return None


def _candles(raw, t0, scale):
    """24 байта: сек. от t0, open, close, low, high (int32), обем (float32)."""
    if not raw:
        return []
    r = lzma.decompress(raw)
    out = []
    for i in range(len(r) // 24):
        s, o, c, l, h, v = struct.unpack(">5if", r[i * 24:i * 24 + 24])
        out.append((t0 + s, o / scale, h / scale, l / scale, c / scale, v))
    return out


ASK_MONTHS = 14   # ask свещи само за последните ~14 месеца (спредът по час от денонощието се мери от тях);
                  # за по-старите месеци спредът се попълва с медианата за същия час (data.py) - половин брой заявки


def month_hours(sym, y, m, with_ask=True):
    """{t: (o,h,l,c,v)} за bid и ask от месечните часови файлове; None при мрежова грешка."""
    s = C.SYMBOLS[sym]
    t0 = int(datetime(y, m, 1, tzinfo=timezone.utc).timestamp())
    res = []
    for side in (("BID", "ASK") if with_ask else ("BID",)):
        raw = _get(f"{BASE}{s['duka']}/{y}/{m - 1:02d}/{side}_candles_hour_1.bi5")
        if raw is None:
            return None
        res.append({c[0]: c[1:] for c in _candles(raw, t0, s["scale"])})
    if not with_ask:
        res.append({})
    return res


def day_minutes_to_hours(sym, d):
    """1-мин свещи за деня -> часови (за текущия месец, когато месечният файл още няма)."""
    s = C.SYMBOLS[sym]
    t0 = int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())
    res = []
    for side in ("BID", "ASK"):
        raw = _get(f"{BASE}{s['duka']}/{d.year}/{d.month - 1:02d}/{d.day:02d}/{side}_candles_min_1.bi5")
        if raw is None:
            return None
        hours = {}
        for t, o, h, l, c, v in _candles(raw, t0, s["scale"]):
            if v <= 0:
                continue
            k = t - t % 3600
            b = hours.get(k)
            if b is None:
                hours[k] = [o, h, l, c, v]
            else:
                b[1], b[2], b[3], b[4] = max(b[1], h), min(b[2], l), c, b[4] + v
        res.append({k: tuple(v) for k, v in hours.items()})
    return res


def hour_from_ticks(sym, h0):
    """Един час от тиковия файл (bid/ask) -> ({t: bid o,h,l,c,v}, {t: ask o,h,l,c,v}). Обемът е сумата на
    bid обемите (както при свещите на Dukascopy)."""
    s = C.SYMBOLS[sym]
    g = time.gmtime(h0)
    raw = _get(f"{BASE}{s['duka']}/{g.tm_year}/{g.tm_mon - 1:02d}/{g.tm_mday:02d}/{g.tm_hour:02d}h_ticks.bi5")
    if raw is None:
        return None
    if not raw:
        return [{}, {}]
    r = lzma.decompress(raw)
    asks, bids, vol = [], [], 0.0
    for i in range(len(r) // 20):
        ms, a, b, av, bv = struct.unpack(">3i2f", r[i * 20:i * 20 + 20])
        asks.append(a / s["scale"])
        bids.append(b / s["scale"])
        vol += bv
    if not bids:
        return [{}, {}]
    return [{h0: (bids[0], max(bids), min(bids), bids[-1], round(vol, 2))},
            {h0: (asks[0], max(asks), min(asks), asks[-1], round(vol, 2))}]


def _merge(bid, ask):
    rows = {}
    nan = float("nan")
    for t, (o, h, l, c, v) in bid.items():
        if v <= 0:
            continue
        ao, _, _, ac, _ = ask.get(t, (nan, 0, 0, nan, 0))
        rows[t] = (t, o, h, l, c, ao, ac, round(v, 2))
    return rows


def _legacy(sym):
    return os.path.join(C.DATA, f"{sym}_H1.csv.gz")


def _year_path(sym, y):
    return os.path.join(C.DATA, sym, f"{y}.csv.gz")


def _recent_path(sym):
    return os.path.join(C.DATA, "recent", f"{sym}.csv.gz")


def _read_file(p):
    if not os.path.exists(p):
        return {}
    with gzip.open(p, "rt") as f:
        r = csv.reader(f)
        next(r, None)
        return {int(x[0]): (int(x[0]), *(float(v) if v not in ("", "nan") else float("nan") for v in x[1:])) for x in r}


def read(sym):
    """История (data/fx/SYM/ГГГГ.csv.gz, в git) + последните дни (data/fx/recent/SYM.csv.gz, само в кеша на Actions)."""
    rows = _read_file(_legacy(sym))
    d = os.path.join(C.DATA, sym)
    if os.path.isdir(d):
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".csv.gz"):
                rows.update(_read_file(os.path.join(d, fn)))
    rows.update(_read_file(_recent_path(sym)))
    return rows


def _write_file(p, sym, rows, keys):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    nd = 3 if C.SYMBOLS[sym]["scale"] == 1e3 else 5
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["t", "bo", "bh", "bl", "bc", "ao", "ac", "v"])
    for t in keys:
        x = rows[t]
        w.writerow([x[0]] + ["" if v != v else round(v, nd) for v in x[1:7]] + [x[7]])
    with open(p, "wb") as f:                      # mtime=0: еднакво съдържание -> еднакви байтове (git не вижда промяна)
        with gzip.GzipFile(fileobj=f, mode="wb", mtime=0) as g:
            g.write(buf.getvalue().encode())


def write(sym, rows, recent=False):
    ts = sorted(rows)
    if recent:
        cut = time.time() - 40 * 86400
        _write_file(_recent_path(sym), sym, rows, [t for t in ts if t >= cut])
        return
    by_year = {}
    for t in ts:
        by_year.setdefault(datetime.fromtimestamp(t, timezone.utc).year, []).append(t)
    for y, keys in by_year.items():
        _write_file(_year_path(sym, y), sym, rows, keys)
    if os.path.exists(_legacy(sym)):
        os.remove(_legacy(sym))


def prices(since="2016-01", recent_days=None, only=None):
    today = datetime.now(timezone.utc).date()
    cur_month = (today.year, today.month)
    jobs = []
    symbols = [only] if only else list(C.SYMBOLS)
    have = {sym: read(sym) for sym in symbols}
    for sym in symbols:
        months_have = {(datetime.fromtimestamp(t, timezone.utc).year, datetime.fromtimestamp(t, timezone.utc).month)
                       for t in have[sym]}
        if recent_days is None:
            y, m = map(int, since.split("-"))
            while (y, m) < cur_month:
                # последните 2 месеца се теглят отново (може да са били сглобени от минутни свещи)
                fresh = (today - date(y, m, 1)).days < 62
                if (y, m) not in months_have or fresh:
                    jobs.append(("M", sym, (y, m)))
                m += 1
                if m == 13:
                    y, m = y + 1, 1
        if recent_days:
            last = max(have[sym]) if have[sym] else 0
            gap = (today - datetime.fromtimestamp(last, timezone.utc).date()).days if last else recent_days
            n = max(1, min(recent_days, gap))
        else:
            n = today.day
        for i in range(2, n + 1):                  # завършени дни: 1-мин свещи
            d = today - timedelta(days=i)
            if d.weekday() != 5:
                jobs.append(("D", sym, d))
        # вчера и днес: дневният файл излиза със закъснение -> часовете от тиковите файлове (~1 час закъснение)
        now_h = int(time.time()) // 3600 * 3600
        y0 = int(datetime(today.year, today.month, today.day, tzinfo=timezone.utc).timestamp()) - 86400
        for h0 in range(y0, now_h, 3600):
            if h0 not in have[sym] and datetime.fromtimestamp(h0, timezone.utc).weekday() != 5:
                jobs.append(("H", sym, h0))
    print(f"заявки: {len(jobs)}")

    def run(j):
        kind, sym, a = j
        if kind == "M":
            age = (today.year - a[0]) * 12 + today.month - a[1]
            r = month_hours(sym, *a, with_ask=age <= ASK_MONTHS)
            if r is not None and not r[0] and (today - date(*a, 1)).days < 40:
                d0 = date(*a, 1)                           # месечният файл още липсва -> от минутни
                bid, ask = {}, {}
                d = d0
                while d.month == d0.month:
                    x = day_minutes_to_hours(sym, d) if d.weekday() != 5 else ({}, {})
                    if x is None:
                        return j, None
                    bid.update(x[0]); ask.update(x[1])
                    d += timedelta(days=1)
                r = [bid, ask]
            return j, r
        if kind == "H":
            return j, hour_from_ticks(sym, a)
        return j, day_minutes_to_hours(sym, a)

    fails, done, t0 = 0, 0, time.time()
    with ThreadPoolExecutor(int(os.environ.get("FX_THREADS", "4"))) as ex:
        for (kind, sym, a), r in ex.map(run, jobs):
            done += 1
            if done % 25 == 0:
                print(f"  {done}/{len(jobs)} за {time.time() - t0:.0f} s, неуспешни {fails}", flush=True)
            if r is None:
                fails += 1
                continue
            have[sym].update(_merge(*r))
            if done % 15 == 0:                     # междинен запис (ако job-ът бъде прекъснат)
                for s_ in symbols:
                    write(s_, have[s_], recent=recent_days is not None)
    for sym, rows in have.items():
        # махаме незавършения текущ час (свещта още се образува)
        now_h = int(time.time()) // 3600 * 3600
        rows.pop(now_h, None)
        write(sym, rows, recent=recent_days is not None)
        ts = sorted(rows)
        if ts:
            last = rows[ts[-1]]
            print(f"{sym}: {len(ts)} часа, {datetime.fromtimestamp(ts[0], timezone.utc):%Y-%m-%d} .. "
                  f"{datetime.fromtimestamp(ts[-1], timezone.utc):%Y-%m-%d %H:%M}, последна bid {last[4]}, спред {last[6] - last[4]:.5g}")
        else:
            print(f"{sym}: НЯМА ДАННИ")
    print(f"неуспешни заявки: {fails}")


# ---------------------------------------------------------------- макро
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={}&cosd=2012-01-01"
FRED_SERIES = {
    # 3-месечни междубанкови лихви (OECD, месечни) - лихвен диференциал
    "rate3m_USD": "IR3TIB01USM156N", "rate3m_EUR": "IR3TIB01EZM156N", "rate3m_GBP": "IR3TIB01GBM156N",
    "rate3m_JPY": "IR3TIB01JPM156N", "rate3m_AUD": "IR3TIB01AUM156N", "rate3m_CAD": "IR3TIB01CAM156N",
    # 10-годишни доходности (OECD, месечни)
    "rate10y_USD": "IRLTLT01USM156N", "rate10y_EUR": "IRLTLT01EZM156N", "rate10y_GBP": "IRLTLT01GBM156N",
    "rate10y_JPY": "IRLTLT01JPM156N", "rate10y_AUD": "IRLTLT01AUM156N", "rate10y_CAD": "IRLTLT01CAM156N",
    # дневни: 2-год. лихва на САЩ, 10-год. реална лихва (TIPS), долар индекс (широк)
    "us2y": "DGS2", "real10y": "DFII10", "usd_broad": "DTWEXBGS",
}
COT_CODES = {"EUR": "099741", "GBP": "096742", "JPY": "097741", "AUD": "232741", "CAD": "090741",
             "XAU": "088691", "XAG": "084691", "NDX": "209742"}
COT_URL = ("https://publicreporting.cftc.gov/resource/6dca-aqww.json?cftc_contract_market_code={}"
           "&$where=report_date_as_yyyy_mm_dd%20%3E%3D%20%272014-01-01T00:00:00%27"
           "&$select=report_date_as_yyyy_mm_dd,noncomm_positions_long_all,noncomm_positions_short_all,open_interest_all,"
           "comm_positions_long_all,comm_positions_short_all"
           "&$order=report_date_as_yyyy_mm_dd&$limit=5000")


def macro():
    os.makedirs(C.DATA, exist_ok=True)
    out = {}
    for k, sid in FRED_SERIES.items():
        raw = _get(FRED.format(sid), tries=4)
        if not raw:
            print("ERR", k, sid)
            continue
        ser = []
        for row in csv.reader(io.StringIO(raw.decode())):
            if len(row) == 2 and row[1] not in ("", ".") and row[0][:1].isdigit():
                try:
                    ser.append([row[0], float(row[1])])
                except ValueError:
                    pass
        out[k] = ser
        print("OK", k, len(ser), ser[-1] if ser else None)
    cot = {}
    for cur, code in COT_CODES.items():
        raw = _get(COT_URL.format(code), tries=4)
        try:
            rows = json.loads(raw)
            cot[cur] = [[r["report_date_as_yyyy_mm_dd"][:10], float(r["noncomm_positions_long_all"]),
                         float(r["noncomm_positions_short_all"]), float(r["open_interest_all"]),
                         float(r.get("comm_positions_long_all", "nan")), float(r.get("comm_positions_short_all", "nan"))] for r in rows]
            print("OK COT", cur, len(cot[cur]), cot[cur][-1] if cot[cur] else None)
        except Exception as e:
            print("ERR COT", cur, str(e)[:120])
    # дневни лихви на централните банки (BIS, официални решения) - по-точни и по-актуални от месечните на OECD
    bis = {"US": "USD", "XM": "EUR", "GB": "GBP", "JP": "JPY", "AU": "AUD", "CA": "CAD"}
    raw = _get("https://stats.bis.org/api/v1/data/WS_CBPOL/D." + "+".join(bis) + "/all?startPeriod=2012-01-01&format=csv", tries=4)
    if raw:
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8", "replace"))))
        for area, cur in bis.items():
            ser = []
            for r in rows:
                if r.get("REF_AREA") == area and r.get("OBS_VALUE") not in (None, "", "NaN"):
                    try:
                        ser.append([r["TIME_PERIOD"], float(r["OBS_VALUE"])])
                    except ValueError:
                        pass
            ser.sort()
            if ser:
                # дневната серия се сгъстява до промените (по-малък файл)
                comp = [ser[0]] + [x for a, x in zip(ser, ser[1:]) if x[1] != a[1]] + [ser[-1]]
                out[f"policy_{cur}"] = comp
                print("OK BIS", cur, len(ser), ser[-1])
    else:
        print("ERR BIS")
    if out:
        with open(os.path.join(C.DATA, "macro.json"), "w") as f:
            json.dump(out, f, separators=(",", ":"))
        _fetch_log("macro")
    if cot:
        with open(os.path.join(C.DATA, "cot.json"), "w") as f:
            json.dump(cot, f, separators=(",", ":"))
        _fetch_log("cot")


def _fetch_log(key):
    """Кога последно източникът е дал данни успешно (за таблото: актуалност на източниците)."""
    p = os.path.join(C.DATA, "fetch_log.json")
    try:
        d = json.load(open(p)) if os.path.exists(p) else {}
    except ValueError:
        d = {}
    d[key] = time.strftime("%Y-%m-%d %H:%M:%S+00:00", time.gmtime())
    with open(p, "w") as f:
        json.dump(d, f, indent=1)


YAHOO = {"EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X", "USDJPY": "JPY=X", "AUDUSD": "AUDUSD=X", "USDCAD": "CAD=X",
         "XAUUSD": "GC=F", "XAGUSD": "SI=F", "NAS100": "^NDX"}


def crosscheck():
    """Независим източник (Yahoo Finance, дневни затваряния) за проверка на достоверността на цените."""
    out = {}
    p2 = int(time.time())
    for sym, y in YAHOO.items():
        raw = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(y)}?period1=1451606400&period2={p2}&interval=1d", tries=3)
        try:
            j = json.loads(raw)["chart"]["result"][0]
            ts, cl = j["timestamp"], j["indicators"]["quote"][0]["close"]
            out[sym] = [[t, c] for t, c in zip(ts, cl) if c]
            print("OK Yahoo", sym, len(out[sym]))
        except Exception as e:
            print("ERR Yahoo", sym, str(e)[:100])
    if out:
        with open(os.path.join(C.DATA, "crosscheck.json"), "w") as f:
            json.dump(out, f, separators=(",", ":"))
        _fetch_log("crosscheck")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "prices"
    if cmd == "prices":
        prices(only=sys.argv[2] if len(sys.argv) > 2 else None)
    elif cmd == "recent":
        prices(recent_days=10)
    elif cmd == "macro":
        macro()
        crosscheck()
