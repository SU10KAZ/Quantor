'use client';

import { useWorkspaceStore, type LeftTab, type WorkspaceMode } from '@/store/workspace';

import type { ISheetMeasuring } from './SheetStrip';

interface IMeasuringInput {
  readonly cadOn: boolean;
  readonly mode: WorkspaceMode;
  readonly activeTab: LeftTab;
  readonly access: { readonly enabled: boolean; readonly hint?: string };
  /** Роль и экран позволяют рисовать; нет - измерения только смотрят. */
  readonly canMeasure: boolean;
  readonly compact: boolean;
  readonly guardDrafts: (action: () => void) => void;
  /** Вернуть инструмент «Выбор» и бросить черновики на плане. */
  readonly onPointer: () => void;
}

export type SheetMeasuringState = Omit<ISheetMeasuring, 'tools'>;

/**
 * Обмер листа: «Измерить» открывает чертёж без контуров, список обмеров слева и инструменты в
 * полосе, «Готово» возвращает лист.
 */
export const useSheetMeasuring = ({
  cadOn,
  mode,
  activeTab,
  access,
  canMeasure,
  compact,
  guardDrafts,
  onPointer,
}: IMeasuringInput): SheetMeasuringState => {
  const setMode = useWorkspaceStore((state) => state.setMode);
  const setLeftTab = useWorkspaceStore((state) => state.setLeftTab);
  const closeRight = useWorkspaceStore((state) => state.closeRight);
  const setCompactPane = useWorkspaceStore((state) => state.setCompactPane);
  return {
    on: activeTab === 'takeoff' || (cadOn && mode === 'sheets'),
    blocked: access.enabled ? null : (access.hint ?? 'Обмер выключен'),
    label: canMeasure ? 'Измерить' : 'Обмеры',
    onStart: () =>
      guardDrafts(() => {
        closeRight();
        if (cadOn) setMode('sheets');
        setLeftTab('takeoff');
        // Строки обмера стоят слева: свёрнутая панель их прятала бы.
        if (compact) setCompactPane('left');
        else useWorkspaceStore.setState({ leftCollapsed: false });
      }),
    onDone: () => {
      onPointer();
      closeRight();
      if (cadOn) setMode('cad');
      setLeftTab('documents');
      setCompactPane(null);
    },
  };
};
