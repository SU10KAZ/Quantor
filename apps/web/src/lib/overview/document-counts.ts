import type { CadDocumentSummaryRead, CadProjectFloorsRead } from '@quantor/api-client';

import { uniqueSheets } from './floor-groups';

/** Все листы ответа без повторов: типовой лист стоит на каждом своём этаже. */
export const allSheets = (floors: Pick<CadProjectFloorsRead, 'groups' | 'unknown_floor'>) =>
  uniqueSheets([
    ...floors.groups.flatMap((group) => group.floors.flatMap((floor) => floor.sheets)),
    ...floors.unknown_floor,
  ]);

const COUNTERS = {
  done: 'sheets_done',
  review: 'sheets_review',
  failed: 'sheets_failed',
  running: 'sheets_running',
  idle: 'sheets_idle',
} as const;

/**
 * Счётчики листов по документам из ответа по этажам: в том же виде, что отдаёт сводка проекта, но без
 * второго тяжёлого запроса.
 */
export const documentCounts = (
  floors: Pick<CadProjectFloorsRead, 'groups' | 'unknown_floor'> | undefined,
): ReadonlyMap<string, CadDocumentSummaryRead> => {
  const counts = new Map<string, CadDocumentSummaryRead>();
  for (const sheet of floors ? allSheets(floors) : []) {
    const row = counts.get(sheet.document_id) ?? {
      document_id: sheet.document_id,
      sheets_total: 0,
      sheets_done: 0,
      sheets_review: 0,
      sheets_failed: 0,
      sheets_running: 0,
      sheets_idle: 0,
    };
    const field = COUNTERS[sheet.state];
    counts.set(sheet.document_id, {
      ...row,
      sheets_total: row.sheets_total + 1,
      [field]: (row[field] ?? 0) + 1,
    });
  }
  return counts;
};
