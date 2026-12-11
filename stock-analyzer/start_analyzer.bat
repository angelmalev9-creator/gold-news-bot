@echo off
cd /d "%~dp0"
echo Instaliram/obnovyavam bibliotekite...
python -m pip install -q --upgrade -r requirements.txt
echo Startiram analizatora na http://127.0.0.1:8765
python server.py
pause
