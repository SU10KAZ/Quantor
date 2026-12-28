import type { CadFloorSheetRead, CadProjectFloorsRead } from '@quantor/api-client';

import { allSheets } from './document-counts';

/** Одно следующее действие по проекту: от него зависит единственная главная кнопка «Обзора». */
export type NextStep =
  /** Данных ещё нет: предлагать нечего. */
  | { readonly kind: 'wait' }
  | { readonly kind: 'review'; readonly sheet: CadFloorSheetRead }
  | { readonly kind: 'errors'; readonly sheets: readonly CadFloorSheetRead[] }
  /** Запуск расчёта есть только у документа: открывается первый, где листы не посчитаны. */
  | { readonly kind: 'compute'; readonly documentId: string }
  | { readonly kind: 'running' }
  | { readonly kind: 'volumes' }
  | { readonly kind: 'upload' }
  | { readonly kind: 'open'; readonly href: string }
  /** Файлы есть, а открыть и считать нечего; причина - словами. */
  | { readonly kind: 'blocked'; readonly reason: string };

export interface INextStepInput {
  /** Сколько документов в проекте; `null` - список ещё не пришёл. */
  readonly documents: number | null;
  /** `null` - расчёт листов закрыт флагом; `undefined` - ответ ещё не пришёл. */
  readonly floors: CadProjectFloorsRead | null | undefined;
  readonly sheetsHref: string | null;
  readonly blockedReason: string;
}

export const nextStep = ({
  documents,
  floors,
  sheetsHref,
  blockedReason,
}: INextStepInput): NextStep => {
  if (documents === 0) return { kind: 'upload' };
  if (floors === undefined) return { kind: 'wait' };
  if (floors !== null && floors.sheets_total > 0) {
    if (floors.next_review) return { kind: 'review', sheet: floors.next_review };
    const sheets = allSheets(floors);
    const failed = sheets.filter((sheet) => sheet.state === 'failed');
    if (failed.length > 0) return { kind: 'errors', sheets: failed };
    const idle = sheets.find((sheet) => sheet.state === 'idle');
    if (idle) return { kind: 'compute', documentId: idle.document_id };
    return floors.sheets_running > 0 ? { kind: 'running' } : { kind: 'volumes' };
  }
  if (documents === null) return { kind: 'wait' };
  return sheetsHref === null
    ? { kind: 'blocked', reason: blockedReason }
    : { kind: 'open', href: sheetsHref };
};
