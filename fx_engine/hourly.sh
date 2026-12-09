#!/bin/bash
# Един час на двигателя (само PAPER, без брокер, без LLM):
#   свежи свещи -> макро (веднъж на ден) -> проверка на данните -> тестове -> paper стъпка ->
#   forward test -> табло -> пакет за сайта -> commit и push.
# Употреба: bash fx_engine/hourly.sh <клон> [минути за отчета]
# FX_ONLY_REPORT=1: без paper и forward (пълното изследване в main не пипа състоянието на цикъла).
# Грешка в една стъпка не спира останалите: следващият час опитва отново.
set -u
B="${1:-main}"
MINS="${2:-}"
T0=$(date +%s)
log() { echo "[$(date -u +%H:%M:%S)] $*"; }

git pull -q --rebase --autostash -X theirs origin "$B" || { git rebase --abort 2>/dev/null; log "git pull неуспешен"; }

log "данни"
timeout 1200 python -m fx_engine.download recent || log "свалянето на свещите е неуспешно"

# макро (FRED, BIS, CFTC) и сверката с Yahoo - веднъж на ден, не всеки час
if python - <<'PY'
import json, os, sys, time
p = "data/fx/fetch_log.json"
d = json.load(open(p)) if os.path.exists(p) else {}
t = d.get("macro")
old = (not t) or (time.time() - time.mktime(time.strptime(t[:19], "%Y-%m-%d %H:%M:%S")) > 20 * 3600)
sys.exit(0 if old else 1)
PY
then log "макро"; timeout 900 python -m fx_engine.download macro || log "макро: неуспешно"; fi

log "проверка на данните"
python -m fx_engine.datacheck || log "datacheck: грешка"

log "тестове"
FX_TEST_FRESH=1 python -m fx_engine.tests --json data/fx_engine/tests.json > /tmp/fx_tests.log 2>&1
TESTS=$?
tail -n 3 /tmp/fx_tests.log

if [ -z "${FX_ONLY_REPORT:-}" ]; then
  log "paper + forward"
  python -m fx_engine.paper || log "paper: грешка"
  python -m fx_engine.forward || log "forward: грешка"
  python -m fx_engine.sim || log "sim: грешка"
else
  log "paper и forward ги прави постоянният цикъл (FX_ONLY_REPORT)"
fi
log "табло"
python -m fx_engine.dashboard || log "dashboard: грешка"

# минути в GitHub Actions за страницата с разходите (при постоянния цикъл - времето на машината за часа)
T0="$T0" MINS="$MINS" python - <<'PY'
import json, os, time
p = "data/fx_engine/usage.json"
u = json.load(open(p)) if os.path.exists(p) else {}
m = time.strftime("%Y-%m", time.gmtime())
mins = float(os.environ["MINS"]) if os.environ.get("MINS") else (time.time() - float(os.environ["T0"])) / 60
x = u.setdefault("actions_minutes", {})
x[m] = round(x.get(m, 0) + mins, 1)
u.setdefault("runs", {})[m] = u.get("runs", {}).get(m, 0) + 1
json.dump(u, open(p, "w"), indent=1)
PY
python -m fx_engine.export_web || log "export_web: грешка"

git config user.name "fx-engine"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add -A data/fx data/fx_engine engine.html fx_engine/RESULTS.md 2>/dev/null || true
if ! git diff --cached --quiet; then
  git commit -qm "fx-engine: $(date -u +'%Y-%m-%d %H:%M') UTC"
  ok=0
  for i in 1 2 3 4 5 6; do
    if git pull -q --rebase -X theirs origin "$B" && git push -q origin "HEAD:$B"; then ok=1; break; fi
    git rebase --abort 2>/dev/null || true; sleep $((i * 5))
  done
  [ "$ok" = 1 ] && log "записано в $B" || log "push неуспешен (ще опита следващия час)"
fi
[ "$TESTS" = 0 ] || log "ИМА ПАДНАЛИ ТЕСТОВЕ - виж data/fx_engine/tests.json"
exit "$TESTS"
