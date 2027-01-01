/**
 * Тесты scripts/ai.mjs. Каждый запуск идёт в песочнице через QUANTOR_AI_ROOT.
 */
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { after, test } from 'node:test';
import { fileURLToPath } from 'node:url';

const script = join(dirname(fileURLToPath(import.meta.url)), 'ai.mjs');
const sandboxes = [];
after(() => sandboxes.forEach((dir) => rmSync(dir, { recursive: true, force: true })));

const RUNS = 'docs/ai/experiments/runs.jsonl';
const REPORT = 'docs/ai/experiments/REPORT.md';

const card = {
  id: 'demo',
  title: 'Проба',
  track: 'alpha',
  goal: 'Цель | с чертой',
  input: { description: 'лист', ref: 'private/a.pdf', sha256: null },
  reference: 'ручной подсчёт',
  metrics: [
    { key: 'score', title: 'Оценка', unit: '%', better: 'higher' },
    { key: 'extra', title: 'Прочее', unit: null, better: 'target', target: 10 },
  ],
  primary_metric: 'score',
  limits: { cost_usd: null, minutes: null },
  data_policy: { allowed_providers: ['anthropic'], decision: 'синтетика' },
  created: '2026-01-01',
};

const run = (patch = {}) => ({
  task: 'demo',
  model: 'Model A',
  provider: 'anthropic',
  harness: 'cli',
  approach: 'базовый',
  metrics: { score: 50 },
  status: 'done',
  clean: true,
  verdict: 'ок',
  recorded_by: 'тест',
  ...patch,
});

const stateText = (updated = '2099-01-01 00:00') =>
  [
    '# Трек alpha',
    '',
    `Обновлено: ${updated} · тест`,
    ...['Цель', 'Сделано', 'Продолжать отсюда', 'Незавершённое в дереве'].map(
      (name) => `\n## ${name}\n\nтекст`,
    ),
    '\n## Проверка\n\nтекст\n\n## Решения владельца\n\nтекст\n',
  ].join('\n');

const put = (root, path, text) => {
  mkdirSync(dirname(join(root, path)), { recursive: true });
  writeFileSync(join(root, path), text);
};
const get = (root, path) => readFileSync(join(root, path), 'utf8');

const ai = (root, args, input) => {
  const result = spawnSync(process.execPath, [script, ...args], {
    env: { ...process.env, QUANTOR_AI_ROOT: root },
    input: input === undefined ? '' : JSON.stringify(input),
    encoding: 'utf8',
  });
  return { code: result.status, out: result.stdout, all: result.stdout + result.stderr };
};

const makeRepo = () => {
  const root = mkdtempSync(join(tmpdir(), 'quantor-ai-'));
  sandboxes.push(root);
  put(root, 'AGENTS.md', '# Правила\n\n[состояние](docs/ai/STATE.md)\n');
  put(root, 'CLAUDE.md', '@AGENTS.md\n');
  put(root, 'GEMINI.md', 'Читай [правила](AGENTS.md).\n');
  put(
    root,
    'docs/ai/STATE.md',
    '| Трек | Статус |\n| --- | --- |\n| [alpha](state/alpha.md) | активен |\n',
  );
  put(root, 'docs/ai/state/alpha.md', stateText());
  put(root, 'docs/ai/state/_template.md', 'шаблон без разделов\n');
  put(root, 'docs/ai/experiments/tasks/demo.json', JSON.stringify(card));
  put(root, RUNS, '');
  assert.equal(ai(root, ['exp', 'report']).code, 0);
  return root;
};

test('валидная база проходит check', () => {
  const result = ai(makeRepo(), ['check']);
  assert.equal(result.code, 0, result.all);
  assert.match(result.out, /Общая база в порядке/);
});

test('resume показывает очередь трека, отличает ожидание от отключения и учитывает сдачу', () => {
  const root = makeRepo();
  const save = (path, obj) => put(root, 'private/quantor-ops/' + path, JSON.stringify(obj));
  const worker = {
    name: 'TEST-1',
    tracks: ['alpha'],
    folder: 'demo',
    first: 'book',
    retry: 'second',
    steps: 10,
    krSteps: 3,
  };
  const resume = () => ai(root, ['resume', 'alpha']).out;
  save('workers.json', [
    worker,
    { ...worker, name: 'OTHER', tracks: ['beta'] },
    { ...worker, name: 'bad', folder: '../x' },
  ]);
  save('book/pc.json', { time: new Date().toISOString(), completed: 3, failed: 0 });
  save('demo/after/queue.json', { a: { pending: true, follow: true }, b: { pending: false } });
  save('demo/after/worker.json', { state: 'WAIT_KR', time: new Date().toISOString() });
  const text = resume();
  assert.match(text, /TEST-1[\s\S]*Сверка сетей после КР · 3\/10/);
  assert.match(text, /ждёт первую партию.*задач 1, под наблюдением 1/);
  assert.doesNotMatch(text, /OTHER|bad/);
  save('demo/after/worker.json', {
    state: 'EOM',
    time: new Date().toISOString(),
    active: 2,
    free: 7,
    ram: 14,
  });
  assert.match(resume(), /Активных задач 2, свободно около 7 логических CPU и 14 ГиБ/);
  save('book/finished.json', { complete_run: true });
  save('demo/after/worker.json', { state: 'IDLE', time: '2000-01-01' });
  assert.match(resume(), /Первая партия сохранена[\s\S]*связь не подтверждена/);
  save('book/finished.json', { complete_run: false, no_grid: ['X'], checks: { X: 1 } });
  save('second/status.json', { time: new Date().toISOString(), state: 'waiting' });
  assert.match(resume(), /Без привязки КР томов 1[\s\S]*ждёт свободных ресурсов/);
  put(root, 'private/quantor-ops/workers.json', '{');
  assert.doesNotMatch(resume(), /TEST-1/);
});

test('нет раздела состояния — ошибка', () => {
  const root = makeRepo();
  put(root, 'docs/ai/state/alpha.md', stateText().replace('## Проверка', '## Другое'));
  const result = ai(root, ['check']);
  assert.equal(result.code, 1);
  assert.match(result.all, /нет раздела «## Проверка»/);
});

test('AGENTS.md от 24 000 байт — ошибка с обеими причинами', () => {
  const root = makeRepo();
  put(root, 'AGENTS.md', 'я'.repeat(12000));
  const result = ai(root, ['check']);
  assert.equal(result.code, 1);
  assert.match(result.all, /24000.*Antigravity.*Codex/);
});

test('подключение AGENTS.md и битые ссылки проверяются', () => {
  const root = makeRepo();
  put(root, 'GEMINI.md', '@AGENTS.md\n');
  put(root, 'CLAUDE.md', 'см. [правила](AGENTS.md)\n');
  put(root, 'docs/ai/README.md', '[нет](rules/none.md) `[код](x.md)` [веб](https://a.b)\n');
  const result = ai(root, ['check']);
  assert.match(result.all, /GEMINI\.md: нет ссылки/);
  assert.match(result.all, /CLAUDE\.md: нет строки/);
  assert.match(result.all, /битая ссылка rules\/none\.md/);
  assert.doesNotMatch(result.all, /битая ссылка (x\.md|https)/);
});

test('секрет найден, значение не напечатано', () => {
  const root = makeRepo();
  // Собираем конкатенацией, чтобы похожего на секрет литерала не было в репозитории.
  const secret = `sk-${'a1'.repeat(20)}`;
  put(root, 'docs/ai/state/alpha.md', `${stateText()}\nключ ${secret}\n`);
  const result = ai(root, ['check']);
  assert.equal(result.code, 1);
  assert.match(result.all, /alpha\.md:\d+: похоже на секрет/);
  assert.ok(!result.all.includes(secret));
  assert.ok(!ai(root, ['resume', 'alpha']).all.includes(secret));
});

test('exp add дописывает, заполняет id и не портит файл без перевода строки', () => {
  const root = makeRepo();
  const first = run({ model: 'vendor/Model A', tokens: { prompt: 1, cached: null } });
  assert.equal(ai(root, ['exp', 'add'], first).code, 0);
  put(root, RUNS, get(root, RUNS).trimEnd());
  put(root, 'run.json', JSON.stringify(run({ provider: 'other' })));
  const result = ai(root, ['exp', 'add', '--file', join(root, 'run.json')]);
  assert.equal(result.code, 0, result.all);
  assert.match(result.all, /ВНИМАНИЕ: провайдер «other»/);
  const lines = get(root, RUNS).trimEnd().split('\n').map(JSON.parse);
  assert.deepEqual(
    lines.map((l) => l.id),
    ['demo-model-a-1', 'demo-model-a-2'],
  );
  assert.match(lines[0].date, /^\d{4}-\d{2}-\d{2}$/);
  assert.equal(lines[0].commit, null);
  assert.equal(ai(root, ['check']).code, 0);
  assert.match(ai(root, ['exp', 'list']).out, /demo — Проба \(прогонов: 2\)/);
});

test('невалидный прогон ничего не пишет', () => {
  const root = makeRepo();
  const report = get(root, REPORT);
  for (const bad of [run({ metrics: { nope: 1 } }), run({ clean: false })]) {
    assert.equal(ai(root, ['exp', 'add'], bad).code, 1);
  }
  assert.equal(get(root, RUNS), '');
  assert.equal(get(root, REPORT), report);
});

test('лучший называется только среди чистых прогонов с одним входом', () => {
  const root = makeRepo();
  ai(root, ['exp', 'add'], run());
  ai(root, ['exp', 'add'], run({ metrics: { score: 90 }, clean: false, clean_note: 'подсказка' }));
  assert.match(get(root, REPORT), /Лучший не назван: меньше двух/);
  ai(root, ['exp', 'add'], run({ metrics: { score: 70 }, input_sha256: 'abc' }));
  assert.match(get(root, REPORT), /Лучший не назван: разные входы/);
  assert.doesNotMatch(get(root, REPORT), /\*\*/);

  const same = makeRepo();
  ai(same, ['exp', 'add'], run());
  ai(same, ['exp', 'add'], run({ metrics: { score: 70 }, cost_usd: 2, cost_estimated: true }));
  assert.match(get(same, REPORT), /\*\*70\*\*/);
  assert.match(get(same, REPORT), /≈2/);
  assert.doesNotMatch(get(same, REPORT), /Лучший не назван/);
});

test('null показан как «—», черта экранирована в ячейке', () => {
  const root = makeRepo();
  ai(root, ['exp', 'add'], run({ metrics: { score: null }, verdict: 'а|б\nв' }));
  const line = get(root, REPORT)
    .split('\n')
    .find((l) => l.includes('Model A'));
  assert.ok(line.includes('| — | — | — | — | done | да | а\\|б в |'), line);
});

test('supersedes скрывает старый прогон', () => {
  const root = makeRepo();
  ai(root, ['exp', 'add'], run({ verdict: 'старый вывод' }));
  const patch = { verdict: 'новый вывод', supersedes: 'demo-model-a-1' };
  assert.equal(ai(root, ['exp', 'add'], run(patch)).code, 0);
  assert.doesNotMatch(get(root, REPORT), /старый вывод/);
  assert.match(get(root, REPORT), /новый вывод/);
});

test('resume: единственный активный трек и неизвестный трек', () => {
  const root = makeRepo();
  assert.match(ai(root, ['resume']).out, /# Трек alpha/);
  const result = ai(root, ['resume', 'beta']);
  assert.equal(result.code, 1);
  assert.match(result.all, /Доступные: alpha/);
});

test('resume предупреждает об устаревшем состоянии', () => {
  const root = makeRepo();
  execFileSync('git', ['init', '-q'], { cwd: root });
  put(root, 'код.txt', 'правка');
  assert.doesNotMatch(ai(root, ['resume', 'alpha']).out, /могло устареть/);
  put(root, 'docs/ai/state/alpha.md', stateText('2020-01-01 00:00'));
  const result = ai(root, ['resume', 'alpha']);
  assert.match(result.out, /код\.txt/);
  assert.match(result.out, /могло устареть/);
});

const gitIn = (root, ...args) => {
  const config = ['user.name=тест', 'user.email=test@example.com', 'commit.gpgsign=false'];
  const flags = config.flatMap((item) => ['-c', item]);
  return execFileSync('git', [...flags, ...args], { cwd: root, encoding: 'utf8' });
};
const commitAll = (root, subject) => {
  gitIn(root, 'add', '-A');
  gitIn(root, 'commit', '-q', '-m', subject);
};
/** Всё, что напечатано начиная с предупреждения; пусто, если его нет. */
const warning = (root) => {
  const text = ai(root, ['resume', 'alpha']).out;
  const at = text.indexOf('ВНИМАНИЕ');
  return at < 0 ? '' : text.slice(at);
};
/** Репозиторий с одним коммитом: состояние с давней строкой «Обновлено» и код. */
const makeCommitted = () => {
  const root = makeRepo();
  gitIn(root, 'init', '-q');
  put(root, 'docs/ai/state/alpha.md', stateText('2020-01-01 00:00'));
  put(root, 'код.txt', 'первая версия');
  commitAll(root, 'Состояние вместе с кодом');
  return root;
};

test('resume: новее только коммиты кода после коммита состояния', () => {
  const root = makeCommitted();
  assert.equal(warning(root), '');
  put(root, 'docs/ai/README.md', 'только база\n');
  commitAll(root, 'Только база');
  assert.equal(warning(root), '');
  put(root, 'код.txt', 'вторая версия');
  commitAll(root, 'Правка кода без состояния');
  const text = warning(root);
  assert.match(text, /[0-9a-f]{7,} Правка кода без состояния/);
  assert.doesNotMatch(text, /Состояние вместе с кодом|Только база/);
  assert.match(text, /Это может быть работа другого трека/);
});

test('resume: незакоммиченный более новый файл назван, лишнее свёрнуто в «и ещё N»', () => {
  const root = makeCommitted();
  put(root, 'новый.txt', 'правка');
  assert.match(warning(root), /новый\.txt/);
  assert.doesNotMatch(warning(root), /Коммиты:|и ещё/);
  for (let i = 1; i <= 11; i += 1) put(root, `файл-${i}.txt`, 'правка');
  assert.match(warning(root), /и ещё 2\n/);

  const many = makeCommitted();
  for (let i = 1; i <= 7; i += 1) {
    put(many, 'код.txt', `версия ${i}`);
    commitAll(many, `Коммит ${i}`);
  }
  const text = warning(many);
  assert.match(text, /Коммит 7\n/);
  assert.doesNotMatch(text, /Коммит 2\n/);
  assert.match(text, /и ещё 2\n/);
});

test('resume: изменённое в дереве состояние сравнивается с минутой «Обновлено»', () => {
  const root = makeCommitted();
  put(root, 'docs/ai/state/alpha.md', `${stateText('2020-01-01 00:00')}\nдописано\n`);
  assert.match(warning(root), /Состояние вместе с кодом/);
  put(root, 'docs/ai/state/alpha.md', stateText('2099-01-01 00:00'));
  assert.equal(warning(root), '');
});
