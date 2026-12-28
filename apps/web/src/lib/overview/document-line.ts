import type {
  CadDocumentSummaryRead,
  DocumentRead,
  DocumentRevisionRead,
} from '@quantor/api-client';

import type { SheetState } from '@/lib/cad/sheet-state';
import {
  SHEETS_FORMS,
  countOf,
  documentRecognitionStatus,
  geometryStatus,
  type StatusView,
} from '@/lib/format';
import { isViewable } from '@/lib/openability';
import { sheetStatusOf } from '@/lib/sheet-status';

import { STATE_ORDER } from './floor-groups';

/** Что сказать о документе в одной строке: сколько планов и что с ними. */
export interface IDocumentLine {
  /** «24 плана»; `null` - листов ещё нет. */
  readonly size: string | null;
  /** Состояние листов расчёта: самое важное из них. */
  readonly sheets: { readonly state: SheetState; readonly text: string } | null;
  /** Подготовка или распознавание файла, пока они не закончены; норма не показывается. */
  readonly file: StatusView | null;
}

const PLANS_FORMS = ['план', 'плана', 'планов'] as const;

const COUNTERS: Readonly<Record<SheetState, keyof CadDocumentSummaryRead>> = {
  done: 'sheets_done',
  review: 'sheets_review',
  failed: 'sheets_failed',
  running: 'sheets_running',
  idle: 'sheets_idle',
};

const sheetsLine = (counts: CadDocumentSummaryRead): IDocumentLine['sheets'] => {
  const countIn = (state: SheetState): number => Number(counts[COUNTERS[state]] ?? 0);
  const state = STATE_ORDER.find((item) => countIn(item) > 0);
  if (state === undefined) return null;
  const { plural } = sheetStatusOf(state);
  const count = countIn(state);
  return { state, text: count === counts.sheets_total ? plural : `${plural}: ${count}` };
};

export const documentLine = (
  document: DocumentRead,
  latest: DocumentRevisionRead | null,
  counts: CadDocumentSummaryRead | null,
): IDocumentLine => {
  const pages = latest?.source_metadata?.['page_count'];
  const sheetCount =
    latest && latest.sheet_count > 0 ? latest.sheet_count : typeof pages === 'number' ? pages : 0;
  const file = latest
    ? [
        isViewable(document) && latest.geometry_status !== 'ready'
          ? geometryStatus(latest.geometry_status)
          : null,
        documentRecognitionStatus(document.document_kind, latest.processing_status),
      ].find((status) => status !== null && status.tone !== 'success')
    : null;
  const planned = counts !== null && counts.sheets_total > 0;
  return {
    size: planned
      ? countOf(counts.sheets_total, PLANS_FORMS)
      : sheetCount > 0
        ? countOf(sheetCount, SHEETS_FORMS)
        : null,
    sheets: planned ? sheetsLine(counts) : null,
    file: file ?? null,
  };
};
