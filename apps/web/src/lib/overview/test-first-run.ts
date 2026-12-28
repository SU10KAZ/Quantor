import type { CadFirstRunDocumentRead, CadFirstRunRead } from '@quantor/api-client';

/** Ответы «хода первого расчёта» для тестов: синтетика, не данные проекта. */
const COUNTS = {
  pages_total: 0,
  plans_total: 0,
  plans_built: 0,
  plans_done: 0,
  plans_review: 0,
  plans_failed: 0,
  plans_running: 0,
  plans_idle: 0,
  plans_scale_needed: 0,
  plans_over_limit: 0,
} as const;

export const testRunDocument = (
  over: Partial<CadFirstRunDocumentRead> = {},
): CadFirstRunDocumentRead => ({
  ...COUNTS,
  document_id: 'd1',
  revision_id: 'r1',
  name: 'АР1.pdf',
  section: 'ar',
  state: 'idle',
  state_label: 'Не посчитан',
  scale_sheet: null,
  ...over,
});

export const testFirstRun = (
  documents: readonly CadFirstRunDocumentRead[],
  over: Partial<CadFirstRunRead> = {},
): CadFirstRunRead => ({
  ...COUNTS,
  auto_start: false,
  documents_total: documents.length,
  documents_ready: documents.length,
  step: 'contours',
  documents: [...documents],
  ...over,
});
