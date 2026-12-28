import type { BadgeTone } from '@/components/ui';

import type { SheetState } from './cad/sheet-state';

/**
 * Состояние листа: единственный источник слов, тона и значка. На экране у листа ровно одно из пяти
 * слов; этап, причина и что сделать - подробность рядом (`sheetSummary`), а не другое состояние.
 */

/** Кольцо отличает идущий расчёт от остальных состояний и без цвета. */
export type SheetMark = 'dot' | 'ring';

export interface ISheetStatus {
  readonly label: string;
  /** Подпись группы листов: «Приняты», «Не посчитаны». */
  readonly plural: string;
  readonly tone: BadgeTone;
  readonly mark: SheetMark;
}

export type SheetGroup = 'review' | 'failed' | 'running' | 'reviewed' | 'rest';

export const GROUP_OF_STATE: Readonly<Record<SheetState, SheetGroup>> = {
  done: 'reviewed',
  review: 'review',
  failed: 'failed',
  running: 'running',
  idle: 'rest',
};

export const SHEET_STATUS: Readonly<Record<SheetGroup, ISheetStatus>> = {
  review: { label: 'Проверить', plural: 'Проверить', tone: 'warning', mark: 'dot' },
  failed: { label: 'Ошибка', plural: 'Ошибка', tone: 'danger', mark: 'dot' },
  running: { label: 'Считается', plural: 'Считаются', tone: 'accent', mark: 'ring' },
  reviewed: { label: 'Принят', plural: 'Приняты', tone: 'success', mark: 'dot' },
  rest: { label: 'Не посчитан', plural: 'Не посчитаны', tone: 'neutral', mark: 'dot' },
};

/** Подпись состояния листа, общая для списка, строки листа и страницы документа. */
export const sheetStatusOf = (state: SheetState): ISheetStatus =>
  SHEET_STATUS[GROUP_OF_STATE[state]];

/**
 * Открыт не последний расчёт листа: решение по листу относится не к тому, что на экране.
 * Это пометка рядом с состоянием, а не шестое состояние.
 */
export const OLD_RUN_STATUS: { readonly label: string; readonly tone: BadgeTone } = {
  label: 'Прежний расчёт',
  tone: 'warning',
};
