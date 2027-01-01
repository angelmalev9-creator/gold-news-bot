#!/usr/bin/env python3
"""5-мин свещи и дневни данни за много акции от Yahoo (последните ~60 дни), за теста на пробив от отварянето.
  python tools/yahoo_m5.py OUT.pkl.gz"""
import io, sys, time, urllib.request
import numpy as np, pandas as pd, yfinance as yf
UA = {"User-Agent": "Mozilla/5.0"}
rows = []
for u in ("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", "https://en.wikipedia.org/wiki/List_of_S%26P_400_companies", "https://en.wikipedia.org/wiki/List_of_S%26P_600_companies", "https://en.wikipedia.org/wiki/Nasdaq-100"):
    try:
        for t in pd.read_html(io.StringIO(urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30).read().decode())):
            c = [x for x in t.columns if str(x) in ("Symbol", "Ticker")]
            if c and len(t) > 90:
                rows += [str(x).replace(".", "-") for x in t[c[0]]]
                break
    except Exception as e:
        print(u, e)
syms = sorted(set(rows)); print("symbols", len(syms))
M, D = {}, {}
for i in range(0, len(syms), 100):
    part = syms[i:i + 100]
    for iv, per, out in (("5m", "60d", M), ("1d", "6mo", D)):
        for k in range(3):
            try:
                x = yf.download(part, period=per, interval=iv, group_by="ticker", auto_adjust=False, progress=False, threads=True)
                for s in part:
                    if s in x.columns.get_level_values(0):
                        y = x[s][["Open", "High", "Low", "Close", "Volume"]].dropna()
                        if len(y) > 50:
                            out[s] = y.astype("float32")
                break
            except Exception as e:
                print(i, iv, e); time.sleep(20)
    print(i, len(M), len(D), flush=True); time.sleep(3)
pd.to_pickle(dict(m5=M, d1=D), sys.argv[1], compression="gzip")
a = next(iter(M.values())); print(len(M), a.index[0], a.index[-1], len(a))
