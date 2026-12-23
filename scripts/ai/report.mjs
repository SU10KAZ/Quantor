/** Сборка experiments/REPORT.md из карточек и прогонов. */

const flat = (value) => String(value).replace(/\s*[\r\n]+\s*/g, ' ');
const cell = (value) =>
  value == null || value === '' ? '—' : flat(value).replace(/\\/g, '\\\\').replace(/\|/g, '\\|');
const row = (cells) => `| ${cells.join(' | ')} |`;

const pickBest = (card, runs) => {
  const metric = card.metrics.find((m) => m.key === card.primary_metric);
  const value = (run) => run.metrics[metric.key];
  if (!runs.length) return { reason: 'прогонов нет' };
  const eligible = runs.filter((r) => r.status === 'done' && r.clean && value(r) != null);
  if (eligible.length < 2)
    return { reason: 'меньше двух чистых завершённых прогонов со значением главной метрики' };
  if (new Set(eligible.map((r) => r.input_sha256 ?? null)).size > 1)
    return { reason: 'разные входы (input_sha256) у чистых прогонов' };
  const score = (run) => {
    if (metric.better === 'target') return Math.abs(value(run) - metric.target);
    return metric.better === 'lower' ? value(run) : -value(run);
  };
  const min = Math.min(...eligible.map(score));
  return { ids: new Set(eligible.filter((r) => score(r) === min).map((r) => r.id)) };
};

const renderTask = (card, runs) => {
  const { input } = card;
  const reference =
    typeof card.reference === 'string' ? card.reference : JSON.stringify(card.reference);
  const sha = input.sha256 ? `; sha256 ${input.sha256}` : '';
  const lines = [
    `## ${card.id} — ${flat(card.title)}`,
    '',
    `- Трек: ${flat(card.track)}`,
    `- Цель: ${flat(card.goal)}`,
    `- Вход: ${flat(input.description)} (${flat(input.ref)}${sha})`,
    `- Эталон: ${flat(reference)}`,
    '',
  ];
  const best = pickBest(card, runs);
  if (runs.length) {
    const titles = card.metrics.map((m) => cell(m.unit ? `${m.title}, ${m.unit}` : m.title));
    const header = ['Дата', 'Модель', 'Инструмент', 'Подход', ...titles];
    header.push('$', 'Мин', 'Статус', 'Чистый', 'Вывод');
    lines.push(row(header), row(header.map(() => '---')));
    for (const run of runs) {
      const metrics = card.metrics.map((m) => {
        const text = cell(run.metrics[m.key]);
        return m.key === card.primary_metric && best.ids?.has(run.id) ? `**${text}**` : text;
      });
      const cost = run.cost_usd == null ? '—' : `${run.cost_estimated ? '≈' : ''}${run.cost_usd}`;
      lines.push(
        row([
          run.date,
          cell(run.model),
          cell(run.harness),
          cell(run.approach),
          ...metrics,
          cost,
          cell(run.minutes),
          run.status,
          run.clean ? 'да' : 'нет',
          cell(run.verdict),
        ]),
      );
    }
    lines.push('');
  }
  if (best.reason) lines.push(`Лучший не назван: ${best.reason}.`, '');
  return lines;
};

export const renderReport = ({ cards, runs }) => {
  const replaced = new Set(runs.map((r) => r.supersedes).filter(Boolean));
  const actual = runs
    .filter((r) => !replaced.has(r.id))
    .sort((a, b) => a.date.localeCompare(b.date));
  const ids = [...cards.keys()].sort();
  const lines = [
    '# Журнал опытов',
    '',
    'Файл генерируется командой `pnpm ai exp report`, руками не править.',
    '',
  ];
  if (!ids.length) lines.push('Задач пока нет.', '');
  for (const id of ids)
    lines.push(
      ...renderTask(
        cards.get(id),
        actual.filter((r) => r.task === id),
      ),
    );
  const notes = actual.filter((r) => r.clean_note);
  if (notes.length) {
    lines.push('## Примечания о чистоте', '');
    for (const run of notes)
      lines.push(`- ${flat(run.id)} (${run.date}, ${flat(run.model)}): ${flat(run.clean_note)}`);
    lines.push('');
  }
  return lines.join('\n');
};
