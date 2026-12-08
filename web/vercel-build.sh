#!/bin/sh
# Сглобява статичната част на сайта във Vercel: взима index.html, loader.js и config.js от GitHub
# при точно посочен commit (възпроизводимо), в папка public/. Функциите в api/ се качват с деплоя.
# Употреба (build command във Vercel): sh vercel-build.sh <commit sha>
set -e
SHA="${1:?commit sha}"
BASE="https://raw.githubusercontent.com/angelmalev9-creator/gold-news-bot/$SHA/web"
mkdir -p public
for f in index.html loader.js config.js; do
  curl -fsSL --retry 3 "$BASE/$f" -o "public/$f"
done
test "$(wc -c < public/index.html)" -gt 50000
echo "web build from $SHA: $(ls -l public | tail -n +2 | wc -l) files"
