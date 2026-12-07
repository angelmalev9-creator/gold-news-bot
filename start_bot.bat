@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Gold News Bot (DEMO)
echo Стартирам демо робота (ОБРАТНО на новината, риск 100 EUR на сделка)...
python gold_bot.py paper --contrarian --filters rsi_mr --atr-stops
pause
