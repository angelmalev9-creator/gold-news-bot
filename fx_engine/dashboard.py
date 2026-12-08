#!/usr/bin/env python3
"""Таблото: python -m fx_engine.dashboard -> engine.html (самостоятелен HTML, без външни библиотеки)."""
import json
import os

from . import config as C


def _load(p, d=None):
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    return d


def main():
    rep = _load(os.path.join(C.OUT, "report.json"), {})
    st = _load(os.path.join(C.OUT, "paper_state.json"), {})
    tr = _load(os.path.join(C.OUT, "paper_trades.json"), [])
    lp = os.path.join(C.OUT, "paper_log.jsonl")
    log = [json.loads(x) for x in open(lp).read().splitlines()[-400:]] if os.path.exists(lp) else []
    payload = json.dumps({"rep": rep, "paper": st, "trades": tr[-300:], "log": log}, ensure_ascii=False, separators=(",", ":"))
    tpl = open(os.path.join(os.path.dirname(__file__), "dashboard_template.html"), encoding="utf-8").read()
    html = tpl.replace("/*__DATA__*/null", payload.replace("</", "<\\/"))
    with open(C.DASH, "w", encoding="utf-8") as f:
        f.write(html)
    print("табло ->", C.DASH, f"{len(html) // 1024} KB")


if __name__ == "__main__":
    main()
