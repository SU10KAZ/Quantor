import type { CadDocumentSummaryRead, CadProjectSummaryRead } from '@quantor/api-client';

/**
 * Прогресс обработки CAD / монолита КР по альбомам и разделам во вкладке «Для расчёта».
 *
 * Показывается только тогда, когда по альбому или разделу уже проведена работа
 * (есть готовые, требующие проверки или ошибочные листы), чтобы не шуметь на нетронутых.
 */

export type ProgressTone = 'success' | 'warning' | 'danger';

export interface IWorkProgressView {
  readonly done: number;
  readonly total: number;
  readonly tone: ProgressTone;
  readonly label: string;
  readonly title: string;
}

export const cadSummaryByDocument = (
  summary: CadProjectSummaryRead | null | undefined,
): ReadonlyMap<string, CadDocumentSummaryRead> => {
  const map = new Map<string, CadDocumentSummaryRead>();
  for (const item of summary?.documents ?? []) {
    map.set(item.document_id, item);
  }
  return map;
};

const formatSheetsTitle = (
  prefix: string,
  done: number,
  total: number,
  review: number,
  failed: number,
): string => {
  const parts = [`${prefix}: ${done} из ${total}`];
  if (review > 0) parts.push(`проверить: ${review}`);
  if (failed > 0) parts.push(`ошибка: ${failed}`);
  return parts.join(', ');
};

export const documentWorkProgress = (
  summary: CadDocumentSummaryRead | null | undefined,
): IWorkProgressView | null => {
  if (!summary || summary.sheets_total <= 0) return null;
  const review = summary.sheets_review ?? 0;
  const worked = summary.sheets_done + review + summary.sheets_failed;
  if (worked === 0) return null;

  let tone: ProgressTone;
  if (summary.sheets_done === summary.sheets_total) {
    tone = 'success';
  } else if (summary.sheets_done === 0 && review === 0 && summary.sheets_failed > 0) {
    tone = 'danger';
  } else {
    tone = 'warning';
  }

  return {
    done: summary.sheets_done,
    total: summary.sheets_total,
    tone,
    label: `${summary.sheets_done}/${summary.sheets_total}`,
    title: formatSheetsTitle(
      'Принято листов',
      summary.sheets_done,
      summary.sheets_total,
      review,
      summary.sheets_failed,
    ),
  };
};

export const sectionWorkProgress = (
  documentIds: readonly string[],
  byDocument: ReadonlyMap<string, CadDocumentSummaryRead> | undefined,
): IWorkProgressView | null => {
  if (!byDocument || documentIds.length === 0) return null;

  const total = documentIds.length;
  let doneDocs = 0;
  let workedDocs = 0;
  let failedDocs = 0;
  let reviewDocs = 0;
  let sheetsTotal = 0;
  let sheetsDone = 0;
  let sheetsReview = 0;
  let sheetsFailed = 0;

  for (const docId of documentIds) {
    const doc = byDocument.get(docId);
    if (!doc || doc.sheets_total <= 0) continue;

    const review = doc.sheets_review ?? 0;
    sheetsTotal += doc.sheets_total;
    sheetsDone += doc.sheets_done;
    sheetsReview += review;
    sheetsFailed += doc.sheets_failed;

    if (doc.sheets_done + review + doc.sheets_failed > 0) {
      workedDocs += 1;
      if (doc.sheets_done === doc.sheets_total) doneDocs += 1;
      if (review > 0) reviewDocs += 1;
      if (doc.sheets_failed > 0) failedDocs += 1;
    }
  }

  if (workedDocs === 0) return null;

  let tone: ProgressTone;
  if (doneDocs === total) {
    tone = 'success';
  } else if (doneDocs === 0 && reviewDocs === 0 && failedDocs > 0) {
    tone = 'danger';
  } else {
    tone = 'warning';
  }

  const sheetsPart = formatSheetsTitle(
    'принято листов',
    sheetsDone,
    sheetsTotal,
    sheetsReview,
    sheetsFailed,
  );

  return {
    done: doneDocs,
    total,
    tone,
    label: `${doneDocs}/${total}`,
    title: `Принято альбомов: ${doneDocs} из ${total} · ${sheetsPart}`,
  };
};
