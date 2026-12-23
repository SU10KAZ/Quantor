/** Команды exp: запись прогона, отчёт и список задач. */

import { appendFileSync, existsSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fail, head, mask, out, rel, reportPath, runsPath, warn } from './base.mjs';
import { renderReport } from './report.mjs';
import { isObject, loadBase, validateRun } from './validate.mjs';

// Порядок полей прогона в runs.jsonl.
const FIELDS =
  'id task date model provider harness effort approach approach_ref commit input_sha256 metrics cost_usd cost_estimated minutes turns tokens status clean clean_note verdict artifacts recorded_by supersedes'.split(
    ' ',
  );

const writeReport = (base) => writeFileSync(reportPath, renderReport(base));

const today = () => {
  const now = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
};

const nextId = (run, seen) => {
  // У моделей вида «поставщик/имя» в id идёт только имя.
  const slug = String(run.model)
    .split('/')
    .at(-1)
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, '-');
  let n = 1;
  while (seen.has(`${run.task}-${slug}-${n}`)) n += 1;
  return `${run.task}-${slug}-${n}`;
};

const expAdd = (args) => {
  if (args.length && (args[0] !== '--file' || args.length !== 2))
    return fail('ожидается: exp add [--file run.json]');
  let input;
  try {
    input = JSON.parse(readFileSync(args.length ? resolve(args[1]) : 0, 'utf8'));
  } catch {
    return fail('не удалось прочитать прогон: нужен один JSON-объект (--file или stdin)');
  }
  if (!isObject(input)) return fail('прогон должен быть объектом');
  const base = loadBase();
  if (base.errors.length) return fail(['сначала исправьте базу (pnpm ai check):', ...base.errors]);

  const run = Object.fromEntries(FIELDS.map((key) => [key, input[key] ?? null]));
  run.id ??= nextId(input, base.seen);
  run.date ??= today();
  run.cost_estimated ??= false;
  // Явный null значит «коммит неизвестен»: HEAD вместо него не подставляем.
  if (input.commit === undefined) run.commit = head();
  const errors = validateRun(run, base.cards, base.seen);
  const unknown = Object.keys(input).filter((key) => !FIELDS.includes(key));
  if (unknown.length) errors.push(`неизвестные поля: ${unknown.join(', ')}`);
  const line = JSON.stringify(run);
  if (mask(line) !== line) errors.push('в прогоне есть похожее на секрет — уберите');
  if (errors.length) return fail(errors);

  const old = existsSync(runsPath) ? readFileSync(runsPath, 'utf8') : '';
  appendFileSync(runsPath, `${old && !old.endsWith('\n') ? '\n' : ''}${line}\n`);
  base.runs.push(run);
  writeReport(base);
  out(`Записан прогон ${run.id}`);
  if (!base.cards.get(run.task).data_policy.allowed_providers.includes(run.provider))
    warn(
      `\n!!! ВНИМАНИЕ: провайдер «${run.provider}» не разрешён data_policy задачи ${run.task}. ` +
        'Прогон записан, сообщите владельцу. !!!',
    );
};

export const exp = ([command, ...args]) => {
  if (command === 'add') return expAdd(args);
  if (command !== 'report' && command !== 'list') return fail('ожидается: exp add|report|list');
  const base = loadBase();
  if (base.errors.length) return fail(base.errors);
  if (command === 'report') {
    writeReport(base);
    return out(`Отчёт записан: ${rel(reportPath)}`);
  }
  if (!base.cards.size) return out('Задач пока нет.');
  for (const [id, card] of base.cards) {
    const count = base.runs.filter((r) => r.task === id).length;
    out(`${id} — ${card.title} (прогонов: ${count})`);
  }
};
