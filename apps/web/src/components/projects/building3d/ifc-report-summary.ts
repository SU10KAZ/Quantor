import { createElement, Fragment, type FC } from 'react';

interface ISkippedItem {
  readonly reason: string;
  readonly count?: number | null;
}

interface ISkippedGroup {
  readonly label: string;
  readonly count: number;
}

export const groupSkipped = (skipped: readonly ISkippedItem[]): readonly ISkippedGroup[] => {
  // Берём первое совпадение. Причина пропуска стены по высоте может упоминать толщину плиты.
  const groups = [
    { label: 'Проёмы', pattern: /про[ёе]м/i, count: 0 },
    { label: 'Высоты стен/колонн', pattern: /высот|стена или колонна/i, count: 0 },
    { label: 'Толщины плит', pattern: /толщин|плита без подтвержд/i, count: 0 },
    { label: 'Сетка осей', pattern: /сетк[ае]|осей|место неоднозначно/i, count: 0 },
    { label: 'Отметки', pattern: /отметк/i, count: 0 },
    { label: 'На проверке у человека', pattern: /на проверке у человека/i, count: 0 },
    {
      label: 'Пустые виды / нет плана',
      pattern: /нет тел|без контуров|не удалось выделить план/i,
      count: 0,
    },
  ];
  const other = { label: 'Прочее', count: 0 };
  for (const item of skipped) {
    const group = groups.find(({ pattern }) => pattern.test(item.reason)) ?? other;
    group.count += item.count ?? 1;
  }
  return [...groups, other]
    .filter(({ count }) => count > 0)
    .map(({ label, count }) => ({ label, count }));
};

export const SkippedSummaryList: FC<{ readonly skipped: readonly ISkippedItem[] }> = ({
  skipped,
}) => {
  const groups = groupSkipped(skipped);
  if (groups.length === 0) return null;

  return createElement(
    Fragment,
    null,
    createElement('p', { className: 'font-medium text-text' }, 'Пропуски по причинам'),
    createElement(
      'ul',
      { 'aria-label': 'Сводка не вошедших', className: 'flex flex-wrap gap-[var(--s-2)]' },
      groups.map(({ label, count }) =>
        createElement(
          'li',
          { key: label },
          `${label}: `,
          createElement('span', { className: 'font-medium text-text' }, count),
        ),
      ),
    ),
  );
};
