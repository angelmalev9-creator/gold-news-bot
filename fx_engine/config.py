"""Общи настройки: инструменти, разходи, периоди, пътища."""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.environ.get("FX_DATA") or os.path.join(ROOT, "data", "fx")           # цени (H1, bid + ask) и макро данни
OUT = os.environ.get("FX_OUT") or os.path.join(ROOT, "data", "fx_engine")     # резултати от изследването и paper състояние
DASH = os.environ.get("FX_DASH") or os.path.join(ROOT, "engine.html")         # таблото (GitHub Pages: .../gold-news-bot/engine.html)

# Име на Dukascopy, делител на цената, валути (база, котировка)
SYMBOLS = {
    "EURUSD": dict(duka="EURUSD", scale=1e5, base="EUR", quote="USD", name="EUR/USD"),
    "GBPUSD": dict(duka="GBPUSD", scale=1e5, base="GBP", quote="USD", name="GBP/USD"),
    "USDJPY": dict(duka="USDJPY", scale=1e3, base="USD", quote="JPY", name="USD/JPY"),
    "AUDUSD": dict(duka="AUDUSD", scale=1e5, base="AUD", quote="USD", name="AUD/USD"),
    "USDCAD": dict(duka="USDCAD", scale=1e5, base="USD", quote="CAD", name="USD/CAD"),
    "XAUUSD": dict(duka="XAUUSD", scale=1e3, base="XAU", quote="USD", name="XAU/USD"),
    "XAGUSD": dict(duka="XAGUSD", scale=1e3, base="XAG", quote="USD", name="XAG/USD"),
    "NAS100": dict(duka="USATECHIDXUSD", scale=1e3, base="NDX", quote="USD", name="Nasdaq 100"),
}

# Разходи ВЪРХУ измерения спред на Dukascopy (купуваме на ask, продаваме на bid от данните).
# EXTRA = комисионна + приплъзване за ЕДНА страна на сделката, в единици цена.
# Консервативно: типичен ECN брокер ~$7 на лот кръгъл курс (~0.35 пипа на страна) + 0.2-0.3 пипа приплъзване.
EXTRA = {
    "EURUSD": 0.00006, "GBPUSD": 0.00008, "USDJPY": 0.008, "AUDUSD": 0.00006,
    "USDCAD": 0.00008, "XAUUSD": 0.15, "XAGUSD": 0.012, "NAS100": 0.8,
}
# Минимален спред (ако Dukascopy покаже по-малък, ползваме този - ритейл брокерите рядко са по-добри)
MIN_SPREAD = {
    "EURUSD": 0.00006, "GBPUSD": 0.00009, "USDJPY": 0.008, "AUDUSD": 0.00008,
    "USDCAD": 0.0001, "XAUUSD": 0.20, "XAGUSD": 0.02, "NAS100": 1.0,
}
FINANCING_PA = 0.02        # версия 1-2: плосък суап 2% годишно за всяка позиция (пази се за сравнение: SWAP_MODEL="flat")
# Версия 3: суап като при брокерите = лихвена разлика на централните банки (BIS) + надценка на брокера.
# Дълга позиция в BASE/QUOTE плаща (r_quote - r_base) + надценка, къса - (r_base - r_quote) + надценка.
# Злато/сребро: лихва на "базата" ~0 (lease rate); Nasdaq: дивидентна доходност ~0.7%.
SWAP_MODEL = os.environ.get("FX_SWAP", "rates")
SWAP_MARKUP = {"EURUSD": 0.01, "GBPUSD": 0.01, "USDJPY": 0.01, "AUDUSD": 0.01, "USDCAD": 0.01,
               "XAUUSD": 0.01, "XAGUSD": 0.01, "NAS100": 0.025}
BASE_YIELD = {"XAU": 0.0, "XAG": 0.0, "NDX": 0.007}
TARGET_VOL = 0.10          # всеки поток се оразмерява за ~10% годишна волатилност (при вход)
MAX_LEVER = 5.0

START = "2016-01-01"
IS_END = "2022-01-01"      # 2016-2021: in-sample (избор на параметри); 2022+ : out-of-sample, не се пипа
WF_START = "2019-01-01"    # walk-forward на обединения двигател: от 2019, ретрениране на 6 месеца
WF_TRAIN_YEARS = 3
WF_STEP_MONTHS = 6

TIMEFRAMES = {"H1": "1h", "H4": "4h", "D1": "1D"}
