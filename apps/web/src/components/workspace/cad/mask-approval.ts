import { reviewState, reviewSteps } from '@/lib/cad/manual-mask-review';

import type { IWorkspaceCadMonolith } from './types';

/** После приёмки сервер не даёт перестроить том, пока лист не вернут на проверку. */
export const MASK_APPROVAL_HINT =
  'После приёмки том не перестроить, пока лист не вернут на проверку.';

const STEPS_PLACE = 'в разделе «Проверка»';

/** Почему лист КР нельзя ни сверять, ни принимать: контуров нет, они считаются или закрыты правкой. */
export const maskCheckBlock = (state: IWorkspaceCadMonolith): string | null => {
  const { sheet, review, masks } = state;
  if (!sheet.has_masks || reviewState(sheet, review?.snapshotId) === 'blocked')
    return 'Готовых контуров на листе нет: принимать нечего.';
  if (state.jobActive) return 'Контуры строятся: принять лист можно, когда построение закончится.';
  if (state.masksError) return `Контуры листа недоступны: ${state.masksError}`;
  if (state.masksLoading) return 'Контуры листа загружаются.';
  if (!masks?.elements.length) return 'Контуров на листе нет: принимать нечего.';
  if (review?.drawing || review?.draft) return 'Сначала сохраните или отмените замечание.';
  if (state.sourcePreview) return 'На экране примерка контура: верните исходный.';
  return null;
};

/** Сервер ждёт пошаговую сверку листа КР, и она не пройдена. */
export const maskStepsLeft = ({ review }: IWorkspaceCadMonolith): boolean =>
  !!review && (review.step === null || review.step < reviewSteps.length);

/** Почему лист КР принять нельзя; `null` - можно. Правила - прежние правила кнопки в «Проверке». */
export const maskApprovalBlock = (state: IWorkspaceCadMonolith): string | null => {
  const early = maskCheckBlock(state);
  if (early !== null) return early;
  const { review } = state;
  if (review) {
    if (review.step === null)
      return `Сначала сверьте лист с PDF ${STEPS_PLACE}: шагов ${reviewSteps.length}.`;
    if (review.step < reviewSteps.length)
      return `Закончите сверку ${STEPS_PLACE}: шаг ${review.step + 1} из ${reviewSteps.length}.`;
    if (review.frameArea || state.focusId)
      return `На экране часть листа: вернитесь к листу целиком ${STEPS_PLACE}.`;
  }
  if (!state.visible) return 'Контуры скрыты: включите их, чтобы принять лист.';
  return null;
};

/** Открытые замечания, которые приёмка закроет: номера те же, что у рамок на листе. */
export const closedByApproval = (sheet: IWorkspaceCadMonolith['sheet']): readonly string[] =>
  (sheet.review_frames ?? []).flatMap((frame, index) =>
    frame.resolved ? [] : [`№${index + 1} · ${frame.comment}`],
  );
