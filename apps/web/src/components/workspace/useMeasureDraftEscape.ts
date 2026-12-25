import { useEffect } from 'react';

import { ESC_OWNERS } from '@/components/workspace/cad/ConstructionCard';
import type { ToolController } from '@/lib/viewer/tool-controller';

/** Начат обмер, не законченный на плане: поставлены точки или тянут вершину. */
export const hasMeasureDraft = (tools: ToolController): boolean => {
  const { points, drag } = tools.getState();
  return points.length > 0 || drag !== null;
};

/**
 * Esc при незаконченном обмере отменяет только черновик: выбранная конструкция и блок остаются,
 * их снимет следующий Esc. Перехват на окне - раньше обработчиков на документе (карточка, холст);
 * `preventDefault` говорит им, что нажатие уже отработано. 3D слушает там же, поэтому вдобавок само
 * спрашивает о черновике: порядок двух перехватов не определён.
 */
export const useMeasureDraftEscape = (tools: ToolController, enabled: boolean): void => {
  useEffect(() => {
    if (!enabled) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented || !hasMeasureDraft(tools)) return;
      if (event.target instanceof Element && event.target.closest(ESC_OWNERS)) return;
      event.preventDefault();
      tools.send({ type: 'cancel' });
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [tools, enabled]);
};
