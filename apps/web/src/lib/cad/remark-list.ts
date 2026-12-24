/** Общий список замечаний: фильтры, поиск, адрес, группы и тексты истории. Без DOM и React. */

import type { CadRemarkEventRead, CadRemarkListItem } from '@quantor/api-client';

import { extractCode, extractMessage } from '@/lib/errors';

import { cadErrorText } from './errors';
import { remarkState, remarkTypeLabel, type RemarkState } from './remarks';

export type RemarkFilter = 'open' | 'mine' | 'check' | 'closed';

export const REMARK_FILTERS: readonly { readonly value: RemarkFilter; readonly label: string }[] = [
  { value: 'open', label: 'Открытые' },
  { value: 'mine', label: 'Мне' },
  { value: 'check', label: 'Сверить' },
  { value: 'closed', label: 'Закрытые' },
];

export const parseRemarkFilter = (value: string | null): RemarkFilter | null =>
  REMARK_FILTERS.find((item) => item.value === value)?.value ?? null;

/** Без `?filter=`: открытые, а если их нет и есть что сверить - «Сверить». */
export const defaultRemarkFilter = (counts: {
  readonly open: number;
  readonly fixed: number;
}): RemarkFilter => (counts.open === 0 && counts.fixed > 0 ? 'check' : 'open');

export const matchesRemarkFilter = (
  item: CadRemarkListItem,
  filter: RemarkFilter,
  userId: string | null,
): boolean => {
  const state = remarkState(item);
  if (filter === 'closed') return state === 'closed';
  if (filter === 'check') return state === 'fixed';
  if (filter === 'mine') return state === 'open' && userId !== null && item.assignee?.id === userId;
  return state === 'open';
};

/** Поиск по тексту (и типу), листу с документом и исполнителю. */
export const matchesRemarkSearch = (item: CadRemarkListItem, search: string): boolean => {
  const needle = search.trim().toLocaleLowerCase('ru');
  if (needle === '') return true;
  return [
    item.comment,
    remarkTypeLabel(item.type),
    item.document,
    item.sheet_label,
    item.assignee?.name ?? '',
  ].some((text) => text.toLocaleLowerCase('ru').includes(needle));
};

/** Значение `?remark=`: `<ревизия>:<ключ>`; в ключе двоеточие допустимо. */
export const remarkRef = (item: Pick<CadRemarkListItem, 'revision_id' | 'remark_key'>): string =>
  `${item.revision_id}:${item.remark_key}`;

export interface IRemarkGroup {
  readonly key: string;
  readonly title: string;
  readonly items: readonly CadRemarkListItem[];
}

/** Группы по документу и листу; порядок - серверный, соседние строки одного листа вместе. */
export const groupRemarks = (items: readonly CadRemarkListItem[]): IRemarkGroup[] => {
  const groups: { key: string; title: string; items: CadRemarkListItem[] }[] = [];
  for (const item of items) {
    const key = `${item.revision_id}:${item.page_index}`;
    const last = groups[groups.length - 1];
    if (last?.key === key) last.items.push(item);
    else groups.push({ key, title: `${item.document} · ${item.sheet_label}`, items: [item] });
  }
  return groups;
};

export type RemarkStateAction = 'fixed' | 'returned' | 'close' | 'reopen';

export const REMARK_STATE_ACTIONS: Readonly<
  Record<RemarkState, readonly { readonly action: RemarkStateAction; readonly label: string }[]>
> = {
  open: [
    { action: 'fixed', label: 'Исправлено' },
    { action: 'close', label: 'Закрыть' },
  ],
  fixed: [
    { action: 'close', label: 'Закрыть' },
    { action: 'returned', label: 'Осталось' },
  ],
  closed: [{ action: 'reopen', label: 'Открыть снова' }],
};

/** Строка истории простым языком; текст ответа показывается отдельно. */
export const remarkEventTitle = ({ kind, text, author_name }: CadRemarkEventRead): string => {
  switch (kind) {
    case 'comment':
      return `${author_name} ответил`;
    case 'assigned':
      return text
        ? `${author_name} назначил исполнителя: ${text}`
        : `${author_name} снял исполнителя`;
    case 'fixed':
      return `${author_name} отметил исправленным`;
    case 'returned':
      return `${author_name} вернул: осталось`;
    case 'closed':
      return `${author_name} закрыл`;
    case 'reopened':
      return `${author_name} открыл снова`;
  }
};

/** Отказ действия: у 409 причину называет сервер, а список уже перечитывается. */
export const remarkActionErrorText = (error: unknown): string => {
  if (extractCode(error) !== 'CAD_REMARK_TRANSITION_INVALID') return cadErrorText(error);
  const reason = extractMessage(error) ?? 'Замечание уже изменено';
  return `${reason.replace(/\.$/, '')}. Список обновлён.`;
};
