#!/usr/bin/env python3
"""Таблото: python -m fx_engine.dashboard -> engine.html (самостоятелен HTML, без външни библиотеки и без мрежа).

Чете само готовите резултати (report.json, datacheck.json, paper_*.json, versions.json, tests.json,
audit_findings.json) - нищо не изчислява наново
и не вика LLM/API. Обновява се автоматично от GitHub Actions всеки час."""
import json
import os

from . import config as C


def _load(p, d=None):
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            try:
                return json.load(f)
            except ValueError:
                return d
    return d


def _slim(rep):
    """Седмичните криви на модулите -> месечни (по-малък файл, същата картина)."""
    for m in rep.get("modules", []):
        c = m.get("curve") or []
        m["curve"] = c[::4] + (c[-1:] if c and (len(c) - 1) % 4 else [])
    return rep


def main():
    out = C.OUT
    rep = _slim(_load(os.path.join(out, "report.json"), {}))
    st = _load(os.path.join(out, "paper_state.json"), {})
    st.pop("last", None)                                   # дублира analysis
    tr = _load(os.path.join(out, "paper_trades.json"), [])
    orders = _load(os.path.join(out, "paper_orders.json"), [])
    dc = _load(os.path.join(out, "datacheck.json"), {})
    lp = os.path.join(out, "paper_log.jsonl")
    log = []
    if os.path.exists(lp):
        for x in open(lp, encoding="utf-8").read().splitlines()[-3000:]:
            try:
                e = json.loads(x)
            except ValueError:
                continue
            log.append([e["t"][:16], e["equity"]])         # за графиката на баланса стига време + баланс
    vers = _load(os.path.join(out, "versions.json"), [])
    for v in vers:
        v.pop("modules", None)                             # таблото показва само обобщението на версиите
    tests = _load(os.path.join(out, "tests.json"), {})
    audit = _load(os.path.join(os.path.dirname(__file__), "audit_findings.json"), {})
    parity = _load(os.path.join(out, "audit", "parity_v2_vs_v3.json"), {})
    parity.pop("modules", None)
    payload = json.dumps({"rep": rep, "paper": st, "trades": tr[-500:], "orders": orders[-300:], "log": log, "dc": dc,
                          "versions": vers, "tests": tests, "audit": audit, "parity": parity},
                         ensure_ascii=False, separators=(",", ":"))
    tpl = open(os.path.join(os.path.dirname(__file__), "dashboard_template.html"), encoding="utf-8").read()
    html = tpl.replace("/*__DATA__*/null", payload.replace("</", "<\\/"))
    with open(C.DASH, "w", encoding="utf-8") as f:
        f.write(html)
    print("табло ->", C.DASH, f"{len(html) // 1024} KB")


if __name__ == "__main__":
    main()
