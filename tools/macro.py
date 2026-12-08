#!/usr/bin/env python3
"""Дневни данни, които гледат професионалистите, за теста на снайпера:
  - 2-годишната лихва на САЩ (FRED DGS2) и на еврозоната (ЕЦБ, крива AAA, 2 г.);
  - позициите на спекулантите във фючърсите на EUR и AUD (CFTC COT, всяка седмица).
  python tools/macro.py -> data/macro/*.csv / *.json"""
import json, os, time, urllib.request
UA = {"User-Agent": "gold-news-bot demo (github.com/angelmalev9-creator/gold-news-bot)"}
os.makedirs("data/macro", exist_ok=True)


def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read().decode()


jobs = {
    "us2y.csv": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS2&cosd=2025-06-01",
    "ea2y.csv": "https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_2Y?startPeriod=2025-06-01&format=csvdata",
    "cot_eur.json": "https://publicreporting.cftc.gov/resource/6dca-aqww.json?cftc_contract_market_code=099741&$order=report_date_as_yyyy_mm_dd%20DESC&$limit=120",
    "cot_aud.json": "https://publicreporting.cftc.gov/resource/6dca-aqww.json?cftc_contract_market_code=232741&$order=report_date_as_yyyy_mm_dd%20DESC&$limit=120",
}
for fn, url in jobs.items():
    try:
        r = get(url)
        with open(os.path.join("data/macro", fn), "w", encoding="utf-8") as f:
            f.write(r)
        print("OK", fn, len(r), "bytes", r.strip().splitlines()[-1][:160] if fn.endswith(".csv") else str(json.loads(r)[0])[:200])
    except Exception as e:
        print("ERR", fn, str(e)[:200])
