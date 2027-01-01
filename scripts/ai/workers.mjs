/** Локальные исполнители. Читаем только сводки, никаких подключений и запуска кода при resume. */
import { lstatSync } from 'node:fs';
import { join } from 'node:path';
import { out, read, root } from './base.mjs';

const ops = join(root, 'private', 'quantor-ops');
const validName = (v) => typeof v === 'string' && /^[a-z0-9][a-z0-9_-]{0,63}$/i.test(v);
const count = (v) => (Number.isSafeInteger(v) && v >= 0 ? v : '?');
const fresh = (v) => {
  if (typeof v?.time !== 'string') return false;
  const age = Date.now() - Date.parse(v?.time);
  return age >= -5000 && age < 45000;
};

function resources(v) {
  if (
    !fresh(v) ||
    v.state === 'no_stats' ||
    !Number.isFinite(v.free) ||
    !(v.ram > 0 && Number.isFinite(v.ram))
  )
    return '';
  const number = (n) => n.toLocaleString('ru-RU', { maximumFractionDigits: 1 });
  return ` Активных задач ${count(v.active)}, свободно около ${number(v.free)} логических CPU и ${number(v.ram)} ГиБ ОЗУ.`;
}

function load(...parts) {
  const file = join(ops, ...parts);
  try {
    const info = lstatSync(file);
    if (info.isFile() && info.size <= 512 * 1024) return JSON.parse(read(file));
  } catch {
    // Папка исполнителя есть только на расчётной машине.
  }
  return null;
}

function firstBatch(worker) {
  const done = load(worker.first, 'finished.json');
  if (done) {
    if (Array.isArray(done.no_grid) && done.no_grid.length && done.complete_run === false) {
      const reports =
        done.checks && typeof done.checks === 'object' ? Object.keys(done.checks).length : '?';
      return `Первая партия частичная. Без привязки КР томов ${done.no_grid.length}. Получено отчётов по сетям ${reports}. Проверить пропуски перед приёмкой.`;
    }
    return done.complete_run === true
      ? 'Первая партия сохранена.'
      : 'Первая партия завершена частично. Проверить ошибки.';
  }
  const progress = load(worker.first, 'pc.json');
  if (!fresh(progress) || progress.state === 'disconnected')
    return 'Нет свежего подтверждения первой партии.';
  const stage = progress.completed >= worker.krSteps ? 'Сверка сетей после КР' : 'Обработка КР';
  return `${stage} · ${count(progress.completed)}/${count(worker.steps)} шагов · сбоев ${count(progress.failed)}.${resources(progress)}`;
}

function retryBatch(dir) {
  if (!validName(dir)) return;
  const done = load(dir, 'finished.json');
  const state = load(dir, 'status.json');
  if (!state && !done) return;
  const modes = new Map([
    ['waiting', 'ждёт свободных ресурсов'],
    ['running', 'выполняется'],
    ['paused', 'пауза из-за нагрузки'],
    ['failed', 'остановлен с ошибкой'],
  ]);
  const mode = done
    ? done.complete_run === true
      ? 'завершён, проверить черновик'
      : 'частичный результат'
    : fresh(state)
      ? (modes.get(state.state) ?? 'уточнить статус')
      : 'нет свежих данных';
  out(`Повторный расчёт КР на сервере · ${mode}. Сводка в private/quantor-ops/${dir}/`);
}

function queue(worker) {
  const dir = worker.folder;
  const client = load(dir, 'after', 'worker.json');
  const db = load(dir, 'after', 'queue.json');
  const last = load(dir, 'after', 'last.json');
  const review = load(dir, 'after', 'review.json');
  const tasks = db && typeof db === 'object' ? Object.values(db) : null;
  const pending = tasks?.filter((job) => job?.pending).length ?? '?';
  const follow = tasks?.filter((job) => job?.follow).length ?? '?';
  const states = new Map([
    ['connected', 'подключён'],
    ['WAIT_KR', 'ждёт первую партию'],
    ['packing', 'подготовка копии'],
    ['download', 'получает копию'],
    ['EOM', 'идут проверки'],
    ['waiting', 'между шагами'],
    ['paused', 'пауза по нагрузке'],
    ['no_stats', 'нет замеров нагрузки'],
    ['upload', 'сдаёт отчёты'],
    ['IDLE', 'готов принять работу'],
    ['BLOCKED', 'нужно проверить входные данные'],
    ['failed', 'сбой подключения'],
    ['offline', 'отключён'],
  ]);
  const mode = fresh(client)
    ? (states.get(client.state) ?? 'уточнить статус')
    : 'связь не подтверждена';
  out(
    `Клиент очереди · ${mode}. В очереди с учётом выданных задач ${pending}, под наблюдением ${follow}.${resources(client)}`,
  );
  if (Array.isArray(review?.excluded) && review.excluded.includes('С8')) {
    out(
      'Внимание! Замер С8 на ПК сделан по прежней версии для этажа −1. Для итогов нужен пересчёт сборщика по Р206.',
    );
  }
  if (last) {
    out(
      `Последняя партия · сбоев ${count(last.failed?.length)}, неполных проверок ${count(last.missing_checks?.length)}, отчётов с изменившимися входами ${count(last.inputs_changed?.length)}. Результаты предварительные.`,
    );
  }
  out(
    `Перед запуском на сервере проверить дубли — python3 -B private/quantor-ops/${dir}/pc_queue.py status`,
  );
}

export function printWorkers(track) {
  const workers = load('workers.json');
  if (!Array.isArray(workers)) return;
  for (const worker of workers) {
    if (!Array.isArray(worker?.tracks) || !worker.tracks.includes(track)) continue;
    if (![worker.name, worker.folder, worker.first].every(validName)) continue;
    out(`\n## Вычисления на ${worker.name}\n${firstBatch(worker)}`);
    queue(worker);
    retryBatch(worker.retry);
  }
}
