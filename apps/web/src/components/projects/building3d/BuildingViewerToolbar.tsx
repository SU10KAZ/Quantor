'use client';

import type { CadBuilding3dGroupRead } from '@quantor/api-client';
import type { FC } from 'react';

import { Button } from '@/components/ui';
import { ALL_GROUPS_KEY } from '@/lib/cad/building-viewer-layout';

import { modelSelect, ModelViewTools } from './ModelViewTools';

interface IBuildingViewerToolbarProps {
  readonly groups: readonly CadBuilding3dGroupRead[];
  /** Выбранная группа или `all` («Весь объект»). */
  readonly groupValue: string;
  readonly onGroupChange: (key: string) => void;
  /** Детальный вид этажа: вместо «Разнести» и «Вписать» - «К зданию». */
  readonly detail: boolean;
  readonly exploded: boolean;
  readonly wallsHidden: boolean;
  /** Кнопки холста недоступны: нет этажей с отметкой или холст не запустился. */
  readonly disabled: boolean;
  readonly onToggleExploded: () => void;
  /** Нет - кнопки стен нет: ими управляет панель вкладки. */
  readonly onToggleWalls?: (() => void) | undefined;
  readonly inside?: boolean;
  /** Нет - кнопки нет: расчётов на этажах здания нет. */
  readonly onToggleInside?: (() => void) | undefined;
  readonly onFit: () => void;
  readonly onBack: () => void;
}

export const BuildingViewerToolbar: FC<IBuildingViewerToolbarProps> = ({
  groups,
  groupValue,
  onGroupChange,
  detail,
  exploded,
  wallsHidden,
  disabled,
  onToggleExploded,
  onToggleWalls,
  inside,
  onToggleInside,
  onFit,
  onBack,
}) => (
  <div className="flex flex-none flex-wrap items-center gap-2 border-b border-border px-3 py-2 max-sm:justify-center">
    {groups.length > 1 && (
      <select
        aria-label="Корпус"
        value={groupValue}
        onChange={(event) => onGroupChange(event.target.value)}
        className={`${modelSelect} w-full sm:w-[260px]`}
      >
        <option value={ALL_GROUPS_KEY}>Весь объект</option>
        {groups.map((group) => (
          <option key={group.key} value={group.key}>
            {`${group.label} · ${group.floor_count} эт.`}
          </option>
        ))}
      </select>
    )}
    {!detail && (
      <ModelViewTools
        inline
        disabled={disabled}
        exploded={exploded}
        onExplode={onToggleExploded}
        wallsHidden={wallsHidden}
        onToggleWalls={onToggleWalls}
        inside={inside}
        onToggleInside={onToggleInside}
        onFit={onFit}
      />
    )}
    {detail && (
      <Button className="ml-auto flex-none md:h-8" onClick={onBack}>
        ← К зданию
      </Button>
    )}
  </div>
);
