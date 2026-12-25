import type { CadRemarkListItem } from '@quantor/api-client';

/** Строка общего списка для тестов. */
export const remarkItem = (patch: Partial<CadRemarkListItem> = {}): CadRemarkListItem => ({
  revision_id: 'r1',
  document: 'АР1.1',
  page_index: 4,
  view: 1,
  job_id: 'j1',
  attempt: 1,
  sheet_label: 'Лист 5',
  remark_key: 'k1',
  type: 'missing_wall',
  comment: 'Нет перегородки',
  reviewer: 'Анна',
  status: 'open',
  bbox_pt: [100, 50, 200, 150],
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-01T10:00:00Z',
  carried: false,
  assignee: null,
  fixed_at: null,
  fixed_by_name: null,
  comments_count: 0,
  last_event_at: null,
  ...patch,
});
