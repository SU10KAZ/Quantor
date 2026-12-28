import type { IWorkspaceCad } from '@/components/workspace/cad/useWorkspaceCad';

/** На плане рисуют рамку, зону или контур либо правят форму зоны. */
export const planBusy = (cad: IWorkspaceCad): boolean =>
  Boolean(cad.capture) ||
  Boolean(cad.zoneCapture) ||
  Boolean(cad.styleCapture) ||
  Boolean(cad.zoneEdit) ||
  Boolean(cad.zoneSplit) ||
  cad.side.monolith?.review?.drawing === true;

/** Начатое на листе CAD: уход на другой лист сотрёт его без вопроса, форм со стражем тут нет. */
export const hasPlanDraft = (cad: IWorkspaceCad): boolean =>
  planBusy(cad) ||
  Boolean(cad.side.view?.remarks?.draft) ||
  Boolean(cad.side.monolith?.review?.draft) ||
  // Образцы стиля остаются на листе и после выхода из режима по Esc.
  Boolean(cad.side.style?.samples.length);
