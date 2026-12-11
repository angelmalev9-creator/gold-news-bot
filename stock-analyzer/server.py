"""Анализатор на акции – локален уеб сървър.

Стартиране:  python server.py   (после отвори http://127.0.0.1:8765)
"""
import os
import sys
import threading
import traceback
import webbrowser

from flask import Flask, jsonify, request, send_from_directory

import analysis
import data

HERE = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder=os.path.join(HERE, "static"), static_url_path="/static")

CHART = {  # таймфрейм на прогнозата -> какво показва графиката
    "1w": ("3mo", "1d"), "1m": ("6mo", "1d"), "3m": ("1y", "1d"),
    "6m": ("2y", "1d"), "1y": ("5y", "1wk"), "3y": ("10y", "1wk"), "day": ("1d", "1m"), "5d": ("5d", "5m"),
}


def guard(fn):
    def wrap(*a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:
            traceback.print_exc()
            return jsonify({"error": f"{type(e).__name__}: {e}"}), 502
    wrap.__name__ = fn.__name__
    return wrap


def sym():
    return (request.args.get("s") or "").strip().upper()[:20]


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/search")
@guard
def api_search():
    q = (request.args.get("q") or "").strip()
    return jsonify(data.search(q) if len(q) >= 1 else [])


@app.get("/api/quote")
@guard
def api_quote():
    return jsonify(data.quote(sym()))


@app.get("/api/history")
@guard
def api_history():
    period, interval = CHART.get(request.args.get("tf", "3m"), CHART["3m"])
    return jsonify({"interval": interval, "bars": data.history(sym(), period, interval)})


@app.get("/api/analysis")
@guard
def api_analysis():
    s = sym()
    fd = data.fundamentals(s)
    q = data.quote(s)
    res = analysis.analyze(fd, request.args.get("tf", "3m"), q.get("price"))
    res["profile"] = analysis.profile(fd)
    return jsonify(data.clean(res))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8765))
    url = f"http://127.0.0.1:{port}"
    print(f"Анализатор на акции: {url}")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=port, threaded=True)
