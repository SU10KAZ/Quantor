import type { CadRemarkListItem } from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import {
  REMARK_FILTERS,
  REMARK_STATE_ACTIONS,
  matchesRemarkFilter,
  matchesRemarkSearch,
  parseRemarkFilter,
  remarkActionErrorText,
  remarkEventTitle,
} from './remark-list';
import { REMARK_STATE_LABELS, remarkState } from './remarks';
import { remarkItem } from './remark-test-data';

const ME = 'u-me';
const open = remarkItem({ remark_key: 'a', assignee: { id: ME, name: 'Пётр' } });
const fixed = remarkItem({ remark_key: 'b', fixed_at: '2026-12-02T10:00:00Z' });
const closed = remarkItem({ remark_key: 'c', status: 'resolved' });
const all: CadRemarkListItem[] = [open, fixed, closed];

const keys = (filter: Parameters<typeof matchesRemarkFilter>[1]) =>
  all.filter((item) => matchesRemarkFilter(item, filter, ME)).map((item) => item.remark_key);

describe('общий список замечаний', () => {
  it('состояния и их названия', () => {
    expect(all.map(remarkState)).toEqual(['open', 'fixed', 'closed']);
    expect(REMARK_STATE_LABELS).toEqual({
      open: 'Открыто',
      fixed: 'Исправлено, сверьте',
      closed: 'Закрыто',
    });
  });

  it('«Открытые» - всё незакрытое, «Сверить» - исправленные из них', () => {
    expect(keys('open')).toEqual(['a', 'b']);
    expect(keys('mine')).toEqual(['a']);
    expect(keys('check')).toEqual(['b']);
    expect(keys('closed')).toEqual(['c']);
    expect(matchesRemarkFilter(open, 'mine', null)).toBe(false);
  });

  it('фильтр из адреса: прежний «Сверить» действует, чужое значение - нет', () => {
    expect(REMARK_FILTERS.map(({ label }) => label)).toEqual(['Открытые', 'Мне', 'Закрытые']);
    expect(parseRemarkFilter('mine')).toBe('mine');
    expect(parseRemarkFilter('check')).toBe('check');
    expect(parseRemarkFilter('чужое')).toBeNull();
  });

  it('поиск по тексту, листу и исполнителю', () => {
    expect(matchesRemarkSearch(open, 'нет перегородки')).toBe(true);
    expect(matchesRemarkSearch(open, 'ЛИСТ 5')).toBe(true);
    expect(matchesRemarkSearch(open, 'пётр')).toBe(true);
    expect(matchesRemarkSearch(open, 'лестница')).toBe(false);
  });

  it('кнопки по состоянию', () => {
    const labels = (state: keyof typeof REMARK_STATE_ACTIONS) =>
      REMARK_STATE_ACTIONS[state].map((item) => item.label);
    expect(labels('open')).toEqual(['Исправлено', 'Закрыть']);
    expect(labels('fixed')).toEqual(['Закрыть', 'Осталось']);
    expect(labels('closed')).toEqual(['Открыть снова']);
  });

  it('история простым языком', () => {
    const event = {
      id: 'e',
      kind: 'assigned' as const,
      text: 'Пётр',
      author_id: null,
      author_name: 'Иван',
      created_at: '2026-12-01T00:00:00Z',
    };
    expect(remarkEventTitle(event)).toBe('Иван назначил исполнителя: Пётр');
    expect(remarkEventTitle({ ...event, text: null })).toBe('Иван снял исполнителя');
    expect(remarkEventTitle({ ...event, kind: 'fixed' })).toBe('Иван отметил исправленным');
  });

  it('409 называет причину сервера и говорит, что список обновлён', () => {
    const refusal = {
      detail: { code: 'CAD_REMARK_TRANSITION_INVALID', message: 'Замечание уже закрыто' },
    };
    expect(remarkActionErrorText(refusal)).toBe('Замечание уже закрыто. Список обновлён.');
  });
});
