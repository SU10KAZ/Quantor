'use client';

import type { FC } from 'react';

import { IconCursor } from '@/components/ui/icons';
import { ToolButton } from '@/components/workspace/Toolbar';

import { MeasureTools } from './MeasureTools';
import type { SheetTakeoff } from './useSheetTakeoff';

interface IStripToolsProps {
  /** Включён «Выбор». */
  readonly pointer: boolean;
  readonly onPointer: () => void;
  /** Обмер, в котором рисуют; `null` - измерения только смотрят. */
  readonly measure: SheetTakeoff | null;
  readonly hint: string | undefined;
  readonly disabled: boolean;
  /** Рисование идёт только при открытых строках обмера: с другой вкладки щелчки ничего не рисуют. */
  readonly onDraw: () => void;
}

/** Инструменты обмера в полосе под чертежом. */
export const StripTools: FC<IStripToolsProps> = ({
  pointer,
  onPointer,
  measure,
  hint,
  disabled,
  onDraw,
}) => (
  <>
    <ToolButton
      label="Выбор"
      hint="V — выбрать измерение на чертеже"
      active={pointer}
      onClick={onPointer}
    >
      <IconCursor width={16} height={16} />
    </ToolButton>
    {measure && (
      <MeasureTools
        toolMode={measure.toolMode}
        itemType={measure.activeItem?.geometry_type ?? null}
        hint={hint}
        disabled={disabled}
        onPick={(next) => {
          onDraw();
          measure.draw(next);
        }}
      />
    )}
  </>
);
