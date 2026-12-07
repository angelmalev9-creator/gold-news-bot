@echo off
chcp 65001 >nul
cd /d "%~dp0"
python gold_bot.py dashboard --contrarian --filters rsi_mr --atr-stops
