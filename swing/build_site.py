"""Сглобява сайта за Vercel:  python -m swing.build_site  -> swing/dist/"""
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "data", "swing")
DIST = os.path.join(HERE, "dist")

if __name__ == "__main__":
    shutil.rmtree(DIST, ignore_errors=True)
    shutil.copytree(os.path.join(HERE, "site"), DIST, ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(DIST, "swing"))
    for f in ("__init__", "strategy", "market", "company", "bot", "universe"):
        shutil.copy(os.path.join(HERE, f + ".py"), os.path.join(DIST, "swing"))
    for f in ("backtest.json", "state.json", "news.json", "lesson.json", "lesson_test.json", "scalp.json", "scalp_test.json", "rush_test.json", "tick_test.json", "pro_test.json", "carmine_test.json", "books_test.json"):
        if os.path.exists(os.path.join(DATA, f)):
            shutil.copy(os.path.join(DATA, f), DIST)
    print(sorted(os.path.relpath(os.path.join(a, x), DIST) for a, _, b in os.walk(DIST) for x in b))
