"""GET /api/analyze?s=NVDA  -> технически анализ, волум профил и финанси за една акция."""
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("XDG_CACHE_HOME", "/tmp")

import pandas as pd  # noqa: E402

from swing.bot import EARN_DAYS, checks, snapshot  # noqa: E402
from swing.company import fundamentals_score  # noqa: E402
from swing.market import Yahoo, clean, stock_frames  # noqa: E402
from swing.strategy import P, features  # noqa: E402

feed = Yahoo()


def analyze(sym, feed=feed, now=None):
    now = now or pd.Timestamp.now(tz="UTC")
    daily, hourly, tz = feed.stock(sym)
    if daily.empty:
        return 404, {"error": "няма такъв символ в Yahoo Finance"}
    d, h, days = stock_frames(daily, hourly, tz, now)
    if len(d) < P["sma_slow"] + 5 or len(h) < 50:
        return 422, {"error": "няма достатъчно история (нужни са около 10 месеца)"}
    f = features(d, h, days)
    r = f.iloc[-1]
    raw = feed.company(sym)
    info = raw.get("info") or {}
    fs = fundamentals_score(raw)
    earn = raw.get("nextEarnings")
    gap = (pd.Timestamp(earn) - pd.Timestamp(f.index[-1].date())).days if earn else None
    out = snapshot(sym, info.get("shortName") or info.get("longName") or sym, "stock", d, h, days, f, fs["score"])
    out["checks"], out["near"] = checks(r, "stock", fs["score"], gap is None or not 0 <= gap <= EARN_DAYS)
    facts = sorted((x for g in fs["groups"] for x in g["factors"] if x["score"] is not None), key=lambda x: x["score"])
    out.update(fund=fs["score"], groups=[[g["name"], g["score"]] for g in fs["groups"]], earnings=earn,
               currency=info.get("currency"), pros=[x["text"] for x in reversed(facts) if x["score"] > 0.15][:4],
               cons=[x["text"] for x in facts if x["score"] < -0.15][:4])
    return 200, clean(out)


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        s = (parse_qs(urlparse(self.path).query).get("s") or [""])[0].strip().upper()
        try:
            code, body = analyze(s) if re.fullmatch(r"[A-Z0-9^][A-Z0-9.\-=^]{0,14}", s) else (400, {"error": "невалиден символ"})
        except Exception as e:
            print(f"{s}: {type(e).__name__}: {e}")
            code, body = 502, {"error": "Yahoo Finance не отговори, опитай пак след минута"}
        data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "public, s-maxage=600, stale-while-revalidate=1800" if code == 200 else "no-store")
        self.end_headers()
        self.wfile.write(data)
