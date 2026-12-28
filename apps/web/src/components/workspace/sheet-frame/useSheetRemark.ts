'use client';

import type {
  CanvasMode,
  IWorkspaceCadMonolith,
  IWorkspaceCadRemarks,
} from '@/components/workspace/cad/types';

import type { ISheetPanel } from './useSheetPanel';
import type { ISheetRemark } from './SheetRow';

interface IRemarkInput {
  /** Лист на экране, а не обмер и не сверка этажа. */
  readonly shown: boolean;
  readonly editing: boolean;
  readonly remarks: IWorkspaceCadRemarks | null;
  readonly canRemark: boolean;
  readonly mask: IWorkspaceCadMonolith | null;
  /** Роль может решать по листу КР: там замечание - часть сверки. */
  readonly canReview: boolean;
  readonly view: CanvasMode;
  /** Показать план: рамку рисуют на нём, 3D на весь экран его закрывает. */
  readonly onShowPlan: () => void;
  readonly panel: ISheetPanel;
}

export interface ISheetRemarks {
  readonly button: ISheetRemark | null;
  /** Роль и лист позволяют оставить замечание. */
  readonly allowed: boolean;
  /** Замечание с карточки: у конструкции место уже отмечено, у листа КР его ещё обводят. */
  readonly fromCard: () => void;
  readonly cancel: () => void;
}

/** «Замечание»: у листа АР - раздел «Замечания», у листа с контурами КР - рамка сверки. */
export const useSheetRemark = ({
  shown,
  editing,
  remarks,
  canRemark,
  mask,
  canReview,
  view,
  onShowPlan,
  panel,
}: IRemarkInput): ISheetRemarks => {
  const review = mask?.review ?? null;
  const revealPlan = () => {
    if (view === '3d') onShowPlan();
  };
  const cancel = () => {
    if (review?.drawing) review.cancelFrame();
    if (remarks?.marking) remarks.onMarkingChange(false);
  };

  if (mask && review) {
    const open = mask.sheet.mask_status !== 'approved' && mask.sheet.has_masks;
    const busy = mask.updating || mask.jobActive === true;
    const start = () => {
      panel.openReview('review');
      if (review.draft) return;
      revealPlan();
      review.startFrame();
    };
    return {
      allowed: canReview && open && !busy,
      button:
        shown && !editing && canReview && open
          ? {
              marking: review.drawing,
              blocked: busy
                ? 'Лист сохраняется или строится: подождите.'
                : !review.snapshotId && mask.masksError
                  ? `Контуры листа недоступны: ${mask.masksError}`
                  : null,
              onClick: () => (review.drawing ? review.cancelFrame() : start()),
            }
          : null,
      fromCard: start,
      cancel,
    };
  }

  return {
    allowed: canRemark,
    button:
      shown && !editing && canRemark && remarks
        ? {
            marking: remarks.marking,
            blocked: remarks.markDisabledReason,
            onClick: () => {
              if (remarks.marking) {
                remarks.onMarkingChange(false);
                return;
              }
              panel.openReview('remarks');
              // Замечание уже начато: форма открыта в панели, вторую рамку не просим.
              if (remarks.draft) return;
              revealPlan();
              remarks.onMarkingChange(true);
            },
          }
        : null,
    fromCard: () => panel.openReview('remarks'),
    cancel,
  };
};
