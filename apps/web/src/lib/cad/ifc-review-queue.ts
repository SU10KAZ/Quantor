import type { CadMaskSourceRead, CadProjectFloorsRead } from '@quantor/api-client';
import { sheetKey } from '@/lib/overview/floor-groups';
import { allSheets } from '@/lib/overview/document-counts';
import { reviewState } from './manual-mask-review';
import { sheetPriority } from './site-review-groups';

const priority = { recheck: 0, open: 1, returned: 2, approved: 3, blocked: 4 };

export function reviewSheets(sources: readonly CadMaskSourceRead[], includeBlocked = false) {
  const rows = sources
    .flatMap((source) =>
      (source.sheets ?? []).map((sheet) => ({
        source,
        file: source.filename,
        revision_id: source.revision_id,
        page_index: sheet.page_index - 1,
        sheet,
        state: reviewState(sheet, source.job_id),
      })),
    )
    .filter(
      (r) => (includeBlocked || r.state !== 'blocked') && r.sheet.revision_id === r.revision_id,
    );
  return [...new Map(rows.map((r) => [sheetKey(r), r])).values()].sort(
    (a, b) =>
      priority[a.state] - priority[b.state] ||
      sheetPriority(a.sheet) - sheetPriority(b.sheet) ||
      a.file.localeCompare(b.file, 'ru', { numeric: true }) ||
      a.revision_id.localeCompare(b.revision_id) ||
      a.page_index - b.page_index,
  );
}

type Row = ReturnType<typeof reviewSheets>[number];

// При ручном переходе продолжаем от выбранного места, затем проходим начало очереди.
export function nextReviewSheet(rows: readonly Row[], current: Row) {
  const at = rows.indexOf(current);
  return [...rows.slice(at + 1), ...rows.slice(0, at)].find(
    (row) =>
      (row.state === 'recheck' || row.state === 'open') && sheetKey(row) !== sheetKey(current),
  );
}

// У АР и ошибок конвейера собственные действия. Заменяем только цель проверки КР.
export function overviewReview(floors: CadProjectFloorsRead, rows: readonly Row[]) {
  const next = floors.next_review;
  if (!next || (!rows.some((row) => sheetKey(row) === sheetKey(next)) && next.section !== 'kr'))
    return { sheet: next, guide: false };
  const pending = new Map(
    allSheets(floors)
      .filter((s) => s.state === 'review')
      .map((s) => [sheetKey(s), s]),
  );
  pending.set(sheetKey(next), next);
  const row = rows.find((r) => r.state !== 'approved' && pending.has(sheetKey(r)));
  return row ? { sheet: pending.get(sheetKey(row))!, guide: true } : { sheet: next, guide: false };
}
