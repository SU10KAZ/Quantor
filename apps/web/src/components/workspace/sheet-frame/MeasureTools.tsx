'use client';

import type { FC } from 'react';

import { ToolButton } from '@/components/workspace/Toolbar';
import type { TakeoffGeometry } from '@/components/workspace/TakeoffPanel';
import type { ToolMode } from '@/lib/viewer/tool-machine';

const TOOLS: readonly (readonly [TakeoffGeometry, string, string])[] = [
  ['count', 'Счёт', 'метки по одной'],
  ['line', 'Линия', 'два щелчка'],
  ['polyline', 'Ломаная', 'Enter — завершить'],
  ['polygon', 'Площадь', 'Enter — завершить'],
];

interface IMeasureToolsProps {
  readonly toolMode: ToolMode;
  /** Тип выбранной строки обмера; `null` - строка не выбрана. */
  readonly itemType: string | null;
  /** Почему обмер закрыт; нет - открыт. */
  readonly hint: string | undefined;
  readonly disabled: boolean;
  readonly onPick: (mode: TakeoffGeometry) => void;
}

/** Инструменты обмера: счёт, линия, ломаная, площадь. */
export const MeasureTools: FC<IMeasureToolsProps> = ({
  toolMode,
  itemType,
  hint,
  disabled,
  onPick,
}) =>
  TOOLS.map(([mode, label, how]) => (
    <ToolButton
      key={mode}
      label={label}
      // Когда подходящей строки нет, подсказка обещает её, а не требует.
      hint={hint ?? (itemType === mode ? how : `${how}; строка «${label}» заведётся сама`)}
      wide
      active={toolMode === mode}
      disabled={disabled}
      onClick={() => onPick(mode)}
    >
      {label}
    </ToolButton>
  ));
