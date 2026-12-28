#!/usr/bin/env bash
#
# Нужны ли тесты бэкенда: backend=false — только если с последнего зелёного CI в main менялись одни
# страницы. Сравнение именно с зелёным прогоном, а не с прошлым пушем: новый пуш отменяет идущий CI, и
# правка бэкенда из отменённого прогона осталась бы непроверенной. Любое сомнение — полный набор.
set -euo pipefail

decide() {
  echo "backend=$1 — $2"
  echo "backend=$1" >> "$GITHUB_OUTPUT"
  exit 0
}

[ "$GITHUB_EVENT_NAME" = push ] || decide true "не пуш в main"
base="$(gh api "repos/$GITHUB_REPOSITORY/actions/workflows/ci.yml/runs?branch=main&event=push&status=success&per_page=1" \
  --jq '.workflow_runs[0].head_sha // empty' 2>/dev/null)" || decide true "список прогонов недоступен"
[ -n "$base" ] || decide true "зелёного прогона нет"
git merge-base --is-ancestor "$base" "$GITHUB_SHA" 2>/dev/null || decide true "$base не предок этого коммита"
changed="$(git diff --name-only --no-renames "$base" "$GITHUB_SHA")" || decide true "сравнение не удалось"

# Каталоги public и __fixtures__ читают тесты бэкенда (test_security_matrix, test_mep_experiment_api).
if other="$(printf '%s\n' "$changed" | grep -vE '^$|^apps/(web|admin)/|^packages/ui/|^docs/ai/')"; then
  decide true "изменено вне страниц: $(printf '%s\n' "$other" | head -n 1)"
fi
if grep -qE '/(public|__fixtures__)/' <<<"$changed"; then
  decide true "изменены файлы страниц, которые читают тесты бэкенда"
fi
decide false "с ${base:0:8} менялись только страницы"
