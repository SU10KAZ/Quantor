'use client';

import { useEffect, useRef } from 'react';

import { closeMaskReview, openTab } from '@/components/workspace/cad/cad-edit-mode';
import type { IWorkspaceCadMonolith } from '@/components/workspace/cad/types';
import type { ICadEditControls, ICadSideMode } from '@/components/workspace/cad/useCadEditMode';
import { useRightHidden } from '@/components/workspace/useRightHidden';
import { useWorkspaceStore } from '@/store/workspace';

interface IPanelInput {
  readonly mode: ICadSideMode;
  readonly controls: ICadEditControls;
  readonly mask: IWorkspaceCadMonolith | null;
  /** Почему панель нужна сама собой: сверка этажа, выбранный блок или измерение, ссылка на раздел. */
  readonly reason: string | null;
  /** Прекратить отметку участка: вместе с панелью закрывается и она. */
  readonly onCancelMarking: () => void;
  /** Закончить обмер: разделы CAD видны только на листе. */
  readonly onLeaveMeasuring: (() => void) | null;
}

export interface ISheetPanel {
  readonly hidden: boolean;
  /** Открыть раздел проверки или правки; режим меняется вслед за разделом. */
  readonly open: (id: string) => void;
  /** Открыть раздел проверки: с правкой он не связан. */
  readonly openReview: (id: string) => void;
  readonly show: () => void;
  readonly close: () => void;
}

/** Правая панель листа: закрыта, пока её не открыли правкой, проверкой, замечанием или из меню. */
export const useSheetPanel = ({
  mode,
  controls,
  mask,
  reason,
  onCancelMarking,
  onLeaveMeasuring,
}: IPanelInput): ISheetPanel => {
  const hidden = useRightHidden();
  const show = useWorkspaceStore((state) => state.openRight);
  const closeRight = useWorkspaceStore((state) => state.closeRight);

  // Панель, открытая сама, сама и закрывается; открытую человеком не трогаем. На узком экране она
  // закрыла бы половину чертежа, поэтому сама не открывается.
  const opened = useRef(false);
  useEffect(() => {
    const store = useWorkspaceStore.getState();
    if (reason !== null) {
      if (store.rightCollapsed) {
        opened.current = true;
        useWorkspaceStore.setState({ rightCollapsed: false });
      }
      return;
    }
    if (opened.current) useWorkspaceStore.setState({ rightCollapsed: true });
    opened.current = false;
  }, [reason]);

  const openReview = (id: string) => {
    onLeaveMeasuring?.();
    opened.current = false;
    mode.setState((current) => openTab(current, id, 'review'));
    show();
  };
  return {
    hidden,
    open: (id) => {
      onLeaveMeasuring?.();
      opened.current = false;
      controls.openPanel(id);
      show();
    },
    openReview,
    show: () => {
      opened.current = false;
      show();
    },
    close: () => {
      if (controls.editing && controls.toggle) {
        // На листе ещё чертят: правка идёт, место возвращается чертежу, панель вернёт полоса.
        if (controls.toggle.block !== null) closeRight();
        else controls.toggle.onToggle();
        return;
      }
      onCancelMarking();
      closeMaskReview(mask);
      closeRight();
    },
  };
};
