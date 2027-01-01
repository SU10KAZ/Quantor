#!/usr/bin/env bash
#
# Ключ образа — хеш всего, из чего он собирается (файлы коммита HEAD и адреса, вшитые в страницы).
#
#   deploy/image-key.sh quantor-api|quantor-web|quantor-admin|quantor-cad-worker|quantor-structural-worker
#
# Одинаковый ключ — одинаковое содержимое: publish.yml не собирает такой образ заново, а вешает
# новый тег на готовый, и update.sh не перезапускает его контейнер. Списки ниже повторяют COPY в
# Dockerfile: новый путь в COPY добавляется и сюда (пропуск — ошибка, см. check_copies). Базовые образы (python, node) в ключ не входят —
# обновить их: publish с rebuild_all.
set -euo pipefail
shopt -s inherit_errexit # ошибка внутри $(…) останавливает скрипт
cd "$(git rev-parse --show-toplevel)"

# Сменить, если правка publish.yml меняет содержимое образов при тех же файлах.
KEY_VERSION=1

# Файлы коммита с хешами; пустой путь — ошибка: опечатка в списке не должна прятать изменения.
files() {
  local path listing
  for path in "$@"; do
    listing="$(git ls-tree -r HEAD -- "$path")"
    [ -n "$listing" ] || { echo "image-key: в коммите нет $path" >&2; return 1; }
    printf '%s\n' "$listing"
  done
}

next_inputs() {
  files .dockerignore deploy/Dockerfile.next package.json pnpm-lock.yaml pnpm-workspace.yaml .npmrc \
    apps/web/package.json apps/admin/package.json packages "apps/$1"
  echo "${PUBLIC_ORIGIN:?нужен PUBLIC_ORIGIN} ${ADMIN_ORIGIN:?нужен ADMIN_ORIGIN}"
}

api_inputs() {
  files .dockerignore deploy/Dockerfile.api apps/api/pyproject.toml apps/api/alembic.ini \
    apps/api/alembic apps/api/app tools/cad_engine/pins.json deploy/docker-compose.yml deploy/update.sh
}

# Поверх образа API; коммит движка и генераторов закреплён в pins.json (входит в api_inputs).
cad_inputs() {
  api_inputs
  files deploy/Dockerfile.cad-worker tools/cad_engine tools/cad_model tools/ifc_core tools/ifc_bridge \
    | awk -F'\t' '$2 !~ /^tools\/cad_(engine|model)\/tests\//'
}

structural_inputs() {
  files .dockerignore deploy/Dockerfile.structural tools/ifc_structural
}

# Всё, что Dockerfile копирует из контекста, обязано входить в ключ: иначе правка такого файла не
# изменила бы ключ и на бой уехал бы прежний образ. deploy/cad-engine/ создаёт сборка по pins.json.
check_copies() {
  local dockerfile="$1" app="$2" source missing
  sed -nE '/^COPY .*--from=/d; s/^COPY +(--[a-z]+(=[^ ]+)? +)*(.*) +[^ ]+$/\3/p' "$dockerfile" \
    | sed "s/\${APP}/$app/g" | tr ' ' '\n' | while read -r source; do
    case "$source" in '' | deploy/cad-engine/*) continue ;; esac
    missing="$(git ls-tree -r --name-only HEAD -- "${source%/\*.py}" \
      | grep -vxF -f <(cut -f2 <<<"$inputs") || true)"
    [ -z "$missing" ] || { echo "image-key: $dockerfile копирует $source, в ключе его нет" >&2; exit 1; }
  done
}

case "${1:-}" in
  quantor-api) inputs="$(api_inputs)"; check_copies deploy/Dockerfile.api '' ;;
  quantor-web) inputs="$(next_inputs web)"; check_copies deploy/Dockerfile.next web ;;
  quantor-admin) inputs="$(next_inputs admin)"; check_copies deploy/Dockerfile.next admin ;;
  quantor-cad-worker) inputs="$(cad_inputs)"; check_copies deploy/Dockerfile.cad-worker '' ;;
  quantor-structural-worker) inputs="$(structural_inputs)"; check_copies deploy/Dockerfile.structural '' ;;
  *) echo "image-key: неизвестный образ '${1:-}'" >&2; exit 1 ;;
esac
printf '%s\n' "$KEY_VERSION" "$1" "$inputs" | sha256sum | cut -c1-32
