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
    {
      label: 'Геометрия контуров',
      pattern: /контур|пересечен|касани|вырожден|шип(?:ы|ов)|геометр/i,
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

interface IMetric {
  readonly label: string;
  readonly value: string | number;
}

/** Ключевые числа готового файла. */
export const IfcMetrics: FC<{ readonly items: readonly IMetric[] }> = ({ items }) =>
  createElement(
    'dl',
    {
      'aria-label': 'Показатели файла IFC',
      className: 'grid grid-cols-2 gap-2 rounded-md border border-border bg-surface/60 p-2.5',
    },
    items.map(({ label, value }) =>
      createElement(
        'div',
        { key: label, className: 'min-w-0' },
        createElement('dt', null, label),
        createElement(
          'dd',
          { className: 'font-medium tabular-nums text-text [overflow-wrap:anywhere]' },
          value,
        ),
      ),
    ),
  );

interface IVerificationIssues {
  readonly issues?: readonly string[];
  readonly disallowed_entities?: readonly string[];
  readonly schema_issues?: readonly string[];
}

/** Длиннее список на экране не читают: он целиком есть в отчёте проверки. */
const ISSUES_SHOWN = 10;

export const countIssues = (verification: IVerificationIssues): number =>
  (verification.issues?.length ?? 0) +
  (verification.disallowed_entities?.length ?? 0) +
  (verification.schema_issues?.length ?? 0);

export const VerificationIssuesDetails: FC<{ readonly verification: IVerificationIssues }> = ({
  verification,
}) => {
  const total = countIssues(verification);
  if (total === 0) return null;

  const groups = [
    { label: 'Замечания модели', items: verification.issues ?? [] },
    { label: 'Запрещённые сущности', items: verification.disallowed_entities ?? [] },
    { label: 'Ошибки схемы', items: verification.schema_issues ?? [] },
  ].filter(({ items }) => items.length > 0);

  return createElement(
    'details',
    null,
    createElement(
      'summary',
      {
        className:
          'min-h-[44px] cursor-pointer content-center text-text focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent',
      },
      `Список замечаний: ${total}`,
    ),
    createElement(
      'div',
      { className: 'grid gap-[var(--s-4)]' },
      groups.map(({ label, items }) =>
        createElement(
          'div',
          { key: label, className: 'grid min-w-0 gap-[var(--s-2)]' },
          createElement('div', { className: 'font-medium text-text' }, `${label}: ${items.length}`),
          createElement(
            'ul',
            { 'aria-label': label, className: 'grid gap-[var(--s-2)]' },
            items
              .slice(0, ISSUES_SHOWN)
              .map((item, index) =>
                createElement('li', { key: index, className: '[overflow-wrap:anywhere]' }, item),
              ),
          ),
          items.length > ISSUES_SHOWN &&
            createElement('div', null, `… и ещё ${items.length - ISSUES_SHOWN}`),
        ),
      ),
    ),
  );
};
