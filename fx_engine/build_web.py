#!/usr/bin/env python3
"""Сглобява уеб платформата за Vercel:  python -m fx_engine.build_web  -> web/

web/index.html  = същото табло като engine.html (dashboard_template.html) + страниците на платформата
                  (fx_engine/web_src/*), но данните се зареждат на живо (Supabase, резервно GitHub),
                  вместо да са вградени.
web/api/*.js    = малки функции на Vercel за котировки, курсове на ЕЦБ и новини (само наблюдение).
Не вика LLM/Claude и няма брокерска интеграция.
"""
import os
import shutil

from . import config as C

HERE = os.path.dirname(__file__)
SRC = os.path.join(HERE, "web_src")
OUT = os.path.join(C.ROOT, "web")

CSS = """
.seg{display:inline-flex;border:1px solid var(--border);border-radius:8px;overflow:hidden}
.seg button{font:inherit;font-size:13px;padding:5px 11px;border:none;background:var(--surface);color:var(--text-2);cursor:pointer}
.seg button+button{border-left:1px solid var(--border)} .seg button.on{background:var(--accent-soft);color:var(--accent);font-weight:600}
.ctl{display:flex;flex-wrap:wrap;gap:14px 22px;align-items:center;margin:4px 0 14px}
.ctl label{font-size:13px;color:var(--text-2);display:inline-flex;gap:8px;align-items:center}
.inp{font:inherit;width:110px;padding:5px 9px;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:var(--text)}
.why{font-size:12.5px;line-height:1.45;color:var(--text-2);max-width:560px}
tr.sel td{background:var(--accent-soft)}
.acc-h{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-bottom:6px}
.acc-h h3{margin:0}
"""

REFRESH = """
// автоматично обновяване: на всеки 2 минути проверява дали има нов пакет данни и презарежда таблото
let GEN = (D && D.generated) || null;
setInterval(async () => { try { const m = await FX_META(); if (m && m.generated && GEN && m.generated != GEN) location.reload(); } catch (e) { } }, 120000);
$("#foot").insertAdjacentHTML("beforeend", `<br>Данни: ${esc(window.FX_SRC || "–")} · пакет ${esc(String((D || {}).generated || "–").slice(0, 16))} UTC`);
"""


def _read(name):
    with open(os.path.join(SRC, name), encoding="utf-8") as f:
        return f.read()


def build():
    tpl = open(os.path.join(HERE, "dashboard_template.html"), encoding="utf-8").read()

    def rep(old, new):
        nonlocal tpl
        assert tpl.count(old) == 1, old[:60]
        tpl = tpl.replace(old, new)

    rep("<title>FX Engine · Табло (PAPER)</title>", "<title>FX Engine · платформа за изследване (PAPER)</title>")
    rep("</style>", CSS + "</style>\n<script src=\"/config.js\"></script>\n<script src=\"/loader.js\"></script>")
    rep("      <!--WEB_NAV-->", _read("nav.html").rstrip())
    rep("    <!--WEB_PAGES-->", _read("pages.html").rstrip())
    rep("/*WEB_JS*/", _read("pages.js"))
    rep("const DATA = /*__DATA__*/null;\n(function(){", "(async function(){\nconst DATA = await window.FX_LOAD();\n(function(){")
    rep("if (/^https?:/.test(location.protocol)) setTimeout(() => location.reload(), 15 * 60 * 1000);", REFRESH)
    i = tpl.rindex("})();\n</script>")
    tpl = tpl[:i] + "})();\n})();\n</script>" + tpl[i + len("})();\n</script>"):]
    os.makedirs(os.path.join(OUT, "api"), exist_ok=True)
    with open(os.path.join(OUT, "index.html"), "w", encoding="utf-8") as f:
        f.write(tpl)
    for n in ("loader.js", "config.js", "vercel.json", "vercel-build.sh"):
        shutil.copy(os.path.join(SRC, n), os.path.join(OUT, n))
    for n in os.listdir(os.path.join(SRC, "api")):
        shutil.copy(os.path.join(SRC, "api", n), os.path.join(OUT, "api", n))
    print("уеб платформа ->", OUT, sorted(os.listdir(OUT)), f"index.html {len(tpl) // 1024} KB")


if __name__ == "__main__":
    build()
