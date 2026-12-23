/** Карточки, прогоны, состояние треков, ссылки, секреты и команда check. */

import { existsSync, statSync } from 'node:fs';
import { dirname, join } from 'node:path';
import {
  aiDir,
  fail,
  listDir,
  out,
  read,
  rel,
  reportPath,
  root,
  runsPath,
  SECRETS,
  stateDir,
  statePath,
  tasksDir,
  walk,
} from './base.mjs';
import { renderReport } from './report.mjs';

// Antigravity обрезает файл правил на 24 000 байт, Codex — на 32 КиБ.
const AGENTS_LIMIT = 24000;
const SECTIONS = 'Цель|Сделано|Продолжать отсюда|Незавершённое в дереве|Проверка|Решения владельца';
const STATUSES = ['done', 'failed', 'aborted'];

export const isObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const isText = (v) => typeof v === 'string' && v.trim() !== '';
const isNumber = (v) => typeof v === 'number' && Number.isFinite(v);
export const isDate = (v) =>
  typeof v === 'string' &&
  /^\d{4}-\d{2}-\d{2}$/.test(v) &&
  !Number.isNaN(Date.parse(v)) &&
  new Date(v).toISOString().startsWith(v);

// ---------- Карточки и прогоны ----------

const checker = () => {
  const errors = [];
  return { errors, need: (ok, message) => ok || errors.push(message) };
};
const optional = (test) => (v) => v == null || test(v);
const isString = (v) => typeof v === 'string';

const isMetric = (m) =>
  isObject(m) &&
  [m.key, m.title].every(isText) &&
  (m.unit === null || isText(m.unit)) &&
  ['higher', 'lower', 'target'].includes(m.better) &&
  (m.better !== 'target' || isNumber(m.target));

const validateCard = (card, id) => {
  if (!isObject(card)) return ['карточка должна быть объектом'];
  const { errors, need } = checker();
  const { input, limits, data_policy: policy } = card;
  need(card.id === id, 'id не совпадает с именем файла');
  for (const key of ['title', 'track', 'goal']) need(isText(card[key]), `не заполнено ${key}`);
  const hasSha = input?.sha256 === null || isText(input?.sha256);
  need(
    isText(input?.description) && isText(input?.ref) && hasSha,
    'input: description, ref, sha256',
  );
  need(card.reference != null && card.reference !== '', 'не заполнено reference');
  const metrics = Array.isArray(card.metrics) ? card.metrics : [];
  need(metrics.length && metrics.every(isMetric), 'metrics: key, title, unit, better, target');
  const keys = metrics.map((m) => m?.key);
  need(new Set(keys).size === keys.length, 'metrics: ключ повторяется');
  need(keys.includes(card.primary_metric), 'primary_metric отсутствует в metrics');
  const isLimit = (v) => v === null || isNumber(v);
  need(isLimit(limits?.cost_usd) && isLimit(limits?.minutes), 'limits: cost_usd и minutes');
  const providers = policy?.allowed_providers;
  need(
    Array.isArray(providers) && providers.every(isText) && isText(policy.decision),
    'data_policy: allowed_providers (список строк) и decision',
  );
  need(isDate(card.created), 'created: нужна дата YYYY-MM-DD');
  return errors;
};

const RUN_RULES = [
  ['id task model provider harness approach verdict recorded_by', isText, 'не заполнено'],
  [
    'effort approach_ref commit input_sha256 clean_note supersedes',
    optional(isString),
    'строка или null',
  ],
  ['cost_usd minutes turns', optional(isNumber), 'число или null'],
  [
    'tokens',
    optional((v) => isNumber(v) || (isObject(v) && Object.values(v).every(optional(isNumber)))),
    'число, объект чисел или null',
  ],
  ['artifacts', optional((v) => [v].flat().every(isString)), 'строка, список строк или null'],
  ['date', isDate, 'нужна дата YYYY-MM-DD'],
  ['cost_estimated clean', (v) => typeof v === 'boolean', 'true или false'],
  ['status', (v) => STATUSES.includes(v), STATUSES.join(' | ')],
  ['metrics', isObject, 'нужен объект'],
];

/** seen — id уже записанных прогонов и их задачи. */
export const validateRun = (run, cards, seen) => {
  if (!isObject(run)) return ['прогон должен быть объектом'];
  const { errors, need } = checker();
  for (const [keys, test, message] of RUN_RULES)
    for (const key of keys.split(' ')) need(test(run[key]), `${key}: ${message}`);
  need(run.clean !== false || isText(run.clean_note), 'clean=false требует clean_note');
  need(!seen.has(run.id), `id ${run.id} уже занят`);
  const known = !run.supersedes || seen.get(run.supersedes) === run.task;
  need(known, 'supersedes: нет такого более раннего прогона этой задачи');
  const card = cards.get(run.task);
  need(card, `нет карточки задачи ${run.task}`);
  if (card && isObject(run.metrics)) {
    const keys = card.metrics.map((m) => m.key);
    for (const [key, value] of Object.entries(run.metrics)) {
      need(keys.includes(key), `метрика ${key} не описана в карточке`);
      need(optional(isNumber)(value), `метрика ${key}: число или null`);
    }
  }
  return errors;
};

export const loadBase = () => {
  const cards = new Map();
  const runs = [];
  const seen = new Map();
  const errors = [];
  // Текст ошибки разбора JSON не выводим: в нём цитируется содержимое файла.
  const parse = (text, where) => {
    try {
      return JSON.parse(text);
    } catch {
      errors.push(`${where}: некорректный JSON`);
      return undefined;
    }
  };
  for (const name of listDir(tasksDir).filter((n) => n.endsWith('.json'))) {
    const path = join(tasksDir, name);
    const card = parse(read(path), rel(path));
    if (card === undefined) continue;
    const id = name.slice(0, -'.json'.length);
    const found = validateCard(card, id);
    errors.push(...found.map((e) => `${rel(path)}: ${e}`));
    if (!found.length) cards.set(id, card);
  }
  const lines = existsSync(runsPath) ? read(runsPath).split('\n') : [];
  for (const [index, line] of lines.entries()) {
    if (!line.trim()) continue;
    const where = `${rel(runsPath)}:${index + 1}`;
    const run = parse(line, where);
    if (run === undefined) continue;
    const found = validateRun(run, cards, seen);
    errors.push(...found.map((e) => `${where}: ${e}`));
    if (!found.length) {
      runs.push(run);
      seen.set(run.id, run.task);
    }
  }
  return { cards, runs, seen, errors };
};

// ---------- Состояние треков ----------

export const tracks = () =>
  listDir(stateDir)
    .filter((n) => n.endsWith('.md') && n !== '_template.md')
    .map((n) => n.slice(0, -'.md'.length));

/** Разделы второго уровня; заголовки внутри блоков кода не считаются. */
const parseSections = (text) => {
  const sections = new Map();
  let current = null;
  let fenced = false;
  for (const line of text.split('\n')) {
    if (/^\s*(```|~~~)/.test(line)) fenced = !fenced;
    const heading = !fenced && /^## +(.+?)\s*$/.exec(line);
    if (heading) {
      current = heading[1];
      sections.set(current, []);
    } else if (current) sections.get(current).push(line);
  }
  return sections;
};

/** Время из строки «Обновлено» (местное) или null. */
export const updatedAt = (text) => {
  const found = /^Обновлено: (\d{4}-\d{2}-\d{2}) ([01]\d|2[0-3]):([0-5]\d) · \S.*$/m.exec(text);
  return found && isDate(found[1]) ? new Date(`${found[1]}T${found[2]}:${found[3]}:00`) : null;
};

const validateState = (text) => {
  const errors = [];
  if (!updatedAt(text)) errors.push('нет строки «Обновлено: YYYY-MM-DD HH:MM · кто»');
  const sections = parseSections(text);
  for (const name of SECTIONS.split('|'))
    if (!sections.has(name)) errors.push(`нет раздела «## ${name}»`);
  const next = sections.get('Продолжать отсюда');
  if (
    next &&
    !next
      .join('\n')
      .replace(/<!--[\s\S]*?-->/g, '')
      .trim()
  )
    errors.push('раздел «Продолжать отсюда» пуст');
  return errors;
};

// ---------- check ----------

const brokenLinks = (path) => {
  const text = read(path)
    .replace(/^\s*(```|~~~)[\s\S]*?^\s*\1.*$/gm, '')
    .replace(/`[^`\n]*`/g, '');
  const errors = [];
  for (const [, raw] of text.matchAll(/\]\(\s*(<[^>\n]*>|(?:[^()\s]|\([^()\s]*\))+)/g)) {
    const link = raw.replace(/^<|>$/g, '');
    if (/^([a-z][a-z0-9+.-]*:|\/\/|#)/i.test(link)) continue;
    let target = link.split(/[#?]/)[0];
    try {
      target = decodeURIComponent(target);
    } catch {
      // Знак % в имени файла без кодирования — проверяем путь как есть.
    }
    const base = target.startsWith('/') ? root : dirname(path);
    if (!existsSync(join(base, target))) errors.push(`${rel(path)}: битая ссылка ${link}`);
  }
  return errors;
};

const findSecrets = (path) => {
  const text = read(path);
  return SECRETS.flatMap(([kind, re]) =>
    [...text.matchAll(re)].map((found) => {
      const line = text.slice(0, found.index).split('\n').length;
      return `${rel(path)}:${line}: похоже на секрет (${kind})`;
    }),
  );
};

export const check = () => {
  const base = loadBase();
  const errors = [...base.errors];

  const agents = join(root, 'AGENTS.md');
  if (!existsSync(agents)) errors.push('нет AGENTS.md в корне');
  else if (statSync(agents).size >= AGENTS_LIMIT)
    errors.push(
      `AGENTS.md: ${statSync(agents).size} байт, нужно меньше ${AGENTS_LIMIT} ` +
        '(Antigravity обрезает файл правил на 24 000 байт, Codex — на 32 КиБ)',
    );
  const includes = [
    ['CLAUDE.md', /^@AGENTS\.md\s*$/m, 'строки @AGENTS.md'],
    ['GEMINI.md', /\]\(AGENTS\.md\)/, 'ссылки ](AGENTS.md)'],
  ];
  for (const [name, pattern, what] of includes) {
    const path = join(root, name);
    if (!existsSync(path)) errors.push(`нет ${name} в корне`);
    else if (!pattern.test(read(path))) errors.push(`${name}: нет ${what}`);
  }

  if (!existsSync(statePath)) errors.push(`нет ${rel(statePath)}`);
  for (const track of tracks()) {
    const path = join(stateDir, `${track}.md`);
    errors.push(...validateState(read(path)).map((e) => `${rel(path)}: ${e}`));
  }

  const files = walk(aiDir);
  for (const path of [agents, ...files.filter((f) => f.endsWith('.md'))])
    if (existsSync(path)) errors.push(...brokenLinks(path));
  for (const path of files.filter((f) => /\.(md|jsonl?)$/.test(f)))
    errors.push(...findSecrets(path));

  // При ошибках в карточках и прогонах отчёт неполон — сравнивать его не с чем.
  if (!base.errors.length && (!existsSync(reportPath) || read(reportPath) !== renderReport(base)))
    errors.push(`${rel(reportPath)} устарел или отсутствует: pnpm ai exp report`);

  if (errors.length) fail(errors);
  else out('Общая база в порядке');
};
