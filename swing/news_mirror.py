"""Взима данните на бота по новини от публичната му страница, за да се показват и в новия вид.

    python -m swing.news_mirror   -> data/swing/news.json

Само четене. Страницата носи данните си като `const D = {...}`.
"""
import json
import os
import sys
import urllib.request

from .months import by_trades

URL = "https://gold-news-bot-teal.vercel.app/"
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "swing", "news.json")


def parse(html):
    i = html.index("const D =") + len("const D =")
    return json.JSONDecoder().raw_decode(html[i:].lstrip())[0]


def trim(d, old=None):
    p, by = d["paper"], lambda k: lambda x: x.get(k) or 0
    bal = p["stats"]["balance"]
    months = by_trades(p["trades"], bal, bal + sum(t.get("float") or 0 for t in p.get("open") or []), d["generated"], old)
    return dict(generated=d["generated"], months=months, price=d.get("live_px"), price_t=d.get("live_t"), now=d.get("now_ind"), cfg=d["cfg"],
                spark=[round(b[-1], 2) for b in d["bars"][-24:]], started=p.get("started"), stats=p["stats"], open=p.get("open") or [],
                trades=sorted(p["trades"], key=by("entry_t"), reverse=True)[:40],
                signals=sorted(p.get("signals") or [], key=by("news_t"), reverse=True)[:40],
                feed=sorted(d.get("feed") or [], key=by("t"), reverse=True)[:30],
                test=dict(stats=d["bt"]["stats"], period=d["bt"].get("period")) if d.get("bt") else None)


def main():
    req = urllib.request.Request(URL, headers={"User-Agent": "gold-news-bot mirror"})
    try:
        with open(OUT, encoding="utf-8") as f:
            old = json.load(f).get("months")
    except (FileNotFoundError, ValueError):
        old = None
    with urllib.request.urlopen(req, timeout=30) as r:
        out = trim(parse(r.read().decode("utf-8")), old)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT + ".tmp", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    os.replace(OUT + ".tmp", OUT)
    print("баланс", out["stats"]["balance"], "сделки", out["stats"]["n"], "отворени", len(out["open"]), "байта", os.path.getsize(OUT))


if __name__ == "__main__":
    sys.exit(main())
