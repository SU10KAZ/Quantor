#!/usr/bin/env bash
#
# Обновление Quantor на сервере (ADR-0032).
#
#   ./update.sh <git-sha>   # выкатить сборку конкретного коммита (так же делается откат)
#   ./update.sh             # перевыкатить текущий выпуск из файла RELEASE: перезапуск всех сервисов
#
# Перезапускаются только сервисы, у которых сменился образ или настройки (compose, .env): правка
# страниц не прерывает API и идущий CAD-расчёт. RESTART_ALL=1 — перезапустить все.
#
# Тег выпуска хранится в RELEASE, а не в .env: .env заполняет владелец, скрипт его не
# меняет. Ручные команды compose — через ./compose.sh, он берёт тег оттуда же.
#
# Порядок: образ API → сверить описание развёртывания с образом → остальные образы → бакет → миграции →
# перезапуск изменившегося → проверка, что образы контейнеров — этого выпуска, и API готов.
#
# docker-compose.yml руками здесь не правится: скрипт берёт его из образа API того же
# коммита. Всё, что настраивается, — в .env; в compose только имена и умолчания.
set -euo pipefail

cd "$(dirname "$0")"

TAG="${1:-$(cat RELEASE 2>/dev/null || true)}"
[ -n "$TAG" ] || { echo "Укажите выпуск: ./update.sh <git-sha>"; exit 1; }
export IMAGE_TAG="$TAG"
SERVICES=(api worker cad-worker structural-worker web admin)
# Повтор текущего выпуска — осознанный перезапуск, а не обновление.
if [ "$TAG" = "$(cat RELEASE 2>/dev/null || true)" ]; then RESTART_ALL="${RESTART_ALL:-1}"; fi

COMPOSE=(docker compose -p quantor -f docker-compose.yml)
# Пилотные настройки api, worker и cad-worker (пилоты обводки, ИИ-петли и автопайплайна, ADR-0055)
# живут в compose.pilot.ui.yml рядом со скриптом: без него каждая выкладка их сбрасывала бы.
if [ "${QUANTOR_PILOT_OVERLAY:-1}" = 1 ] && [ -f compose.pilot.ui.yml ]; then
  COMPOSE+=(-f compose.pilot.ui.yml)
  echo "→ пилотные настройки: compose.pilot.ui.yml"
fi

image_of() {
  local image="quantor-$1"
  [ "$1" = worker ] && image="quantor-api"
  echo "ghcr.io/baldmaxim/${image}:${TAG}"
}

# Нужен ли перезапуск: контейнер не работает, образ другой или другие настройки. Настройки сверяются
# по хешу compose с тегом, под которым контейнер запущен: сам новый тег — не изменение. Не удалось
# сравнить — перезапуск.
needs_restart() {
  local running id ref label hash
  [ "${RESTART_ALL:-0}" = 1 ] && return 0
  read -r running id ref label < <(docker inspect "quantor-$1" --format \
    '{{.State.Running}} {{.Image}} {{.Config.Image}} {{index .Config.Labels "com.docker.compose.config-hash"}}' \
    2>/dev/null) || return 0
  [ "$running" = true ] || return 0
  [ "$id" = "$(docker image inspect "$(image_of "$1")" --format '{{.Id}}' 2>/dev/null)" ] || return 0
  hash="$(IMAGE_TAG="${ref##*:}" "${COMPOSE[@]}" config --hash "$1" 2>/dev/null | awk '{print $2}')"
  [ -n "$hash" ] && [ "$hash" = "$label" ] || return 0
  return 1
}

echo "→ выкатывается ${TAG}"
# Сначала только образ API: из него берётся docker-compose.yml этого выпуска. Остальные
# образы качаются ниже по уже синхронизированному описанию — иначе pull идёт по прежнему
# compose (старые имена и состав сервисов).
# SKIP_PULL=1 — образы уже загружены по ssh (deploy/ship-local.sh), реестр не нужен.
if [ "${SKIP_PULL:-0}" != 1 ]; then
  docker pull "ghcr.io/baldmaxim/quantor-api:${TAG}"
fi

echo -n "→ описание развёртывания: "
tmp_compose="$(mktemp)"
helper="$(docker create "ghcr.io/baldmaxim/quantor-api:${TAG}" true)"
if docker cp "$helper:/app/deploy/docker-compose.yml" "$tmp_compose" 2>/dev/null; then
  if cmp -s "$tmp_compose" docker-compose.yml; then
    echo "совпадает с образом"
  else
    backup="docker-compose.yml.bak-$(date +%Y%m%d-%H%M%S)"
    cp docker-compose.yml "$backup"
    echo "разошлось, обновляю (прежнее в $backup)"
    diff -u "$backup" "$tmp_compose" | sed -n '1,40p' || true
    cp "$tmp_compose" docker-compose.yml
  fi
else
  echo "в образе нет — оставляю как есть"
fi
tmp_self="$(mktemp)"
if docker cp "$helper:/app/deploy/update.sh" "$tmp_self" 2>/dev/null && ! cmp -s "$tmp_self" "$0"; then
  # Подменять скрипт посреди его же выполнения нельзя: bash дочитывает файл по ходу.
  echo "   ! update.sh в образе новее этого. Обновить после выкладки:"
  echo "     docker cp \$(docker create ghcr.io/baldmaxim/quantor-api:${TAG} true):/app/deploy/update.sh $0"
fi
docker rm -f "$helper" >/dev/null 2>&1 || true
rm -f "$tmp_compose" "$tmp_self"

# Именно pull: `up -d` не перекачивает образ, если тег уже есть на диске.
if [ "${SKIP_PULL:-0}" = 1 ]; then
  echo "   pull пропущен (SKIP_PULL=1): образы загружены на сервер"
else
  "${COMPOSE[@]}" pull minio api worker cad-worker structural-worker web admin
fi

# Хранилище и база должны быть подняты до миграций и бакета.
"${COMPOSE[@]}" up -d db minio

echo "→ бакет"
for _ in $(seq 1 15); do
  if "${COMPOSE[@]}" run --rm --no-deps api python -m app.cli ensure-bucket; then break; fi
  sleep 2
done

echo "→ миграции"
"${COMPOSE[@]}" --profile tools run --rm migrate

restart=()
keep=()
for name in "${SERVICES[@]}"; do
  if needs_restart "$name"; then restart+=("$name"); else keep+=("$name"); fi
done
echo "→ перезапуск: ${restart[*]:-не нужен}"
[ "${#keep[@]}" = 0 ] || echo "   без изменений, работают дальше: ${keep[*]}"
# --no-deps: иначе вместе с web пересоздался бы и неизменившийся api — у него другой тег.
# Пустой список передавать нельзя: `up` без имён поднимает все сервисы.
if [ "${#restart[@]}" != 0 ]; then
  "${COMPOSE[@]}" up -d --no-deps --force-recreate "${restart[@]}"
fi

# Сверяется образ, а не тег: у сервиса без изменений тег остаётся от выпуска, где он запущен.
echo "→ из чего собраны контейнеры:"
fail=0
for name in "${SERVICES[@]}"; do
  want="$(docker image inspect "$(image_of "$name")" --format '{{.Id}}' 2>/dev/null || true)"
  got="$(docker inspect "quantor-${name}" --format '{{.Image}}' 2>/dev/null || true)"
  printf '   %-18s %s\n' "quantor-${name}" \
    "$(docker inspect "quantor-${name}" --format '{{.Config.Image}}' 2>/dev/null || echo 'контейнера нет')"
  [ -n "$want" ] && [ "$got" = "$want" ] || { echo "   ✗ образ не из выпуска ${TAG}"; fail=1; }
done

echo -n "→ готовность API: "
state="нет ответа"
for _ in $(seq 1 30); do
  if docker exec quantor-api python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3).status == 200 else 1)" 2>/dev/null; then
    state="готов"
    break
  fi
  sleep 2
done
echo "$state"
[ "$state" = готов ] || fail=1

[ "$fail" = 0 ] || { echo; echo "ВЫКЛАДКА НЕ ЧИСТАЯ — смотрите выше; RELEASE не изменён"; exit 1; }
# Выпуск фиксируется только после чистой выкладки: ./compose.sh и следующий ./update.sh
# без аргумента берут его отсюда.
echo "$TAG" > RELEASE
echo
echo "готово: ${TAG}"
