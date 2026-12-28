#!/usr/bin/env bash
#
# Шаг publish.yml: если образ с тем же содержимым уже есть в реестре, вешает на него теги этого
# коммита вместо сборки.
#
#   deploy/reuse-image.sh <образ>   # пишет key и reused=true|false в GITHUB_OUTPUT
#
# Окружение: REGISTRY, OWNER, GITHUB_SHA, GITHUB_REF, REBUILD_ALL. Реестр не ответил — обычная сборка.
set -euo pipefail

name="$1"
image="${REGISTRY}/${OWNER}/${name}"
key="$(bash "$(dirname "$0")/image-key.sh" "$name")"
echo "key=$key" >> "$GITHUB_OUTPUT"

if [ "${REBUILD_ALL:-false}" = true ]; then
  echo "$name: сборка заново (rebuild_all)"
elif docker buildx imagetools inspect "$image:in-$key" >/dev/null 2>&1; then
  tags=(--tag "$image:$GITHUB_SHA")
  [ "$GITHUB_REF" = refs/heads/main ] && tags+=(--tag "$image:latest")
  if docker buildx imagetools create "${tags[@]}" "$image:in-$key"; then
    echo "$name: без изменений, теги на готовый образ in-$key"
    echo "reused=true" >> "$GITHUB_OUTPUT"
    exit 0
  fi
fi
echo "$name: сборка (in-$key)"
echo "reused=false" >> "$GITHUB_OUTPUT"
