'use client';

import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import { useState, type FC } from 'react';

import { Button } from '@/components/ui';
import { CadBuilding3dLazy } from '@/components/workspace/cad/building3d/CadBuilding3dLazy';
import type { ICadViewParams } from '@/lib/cad/view-queries';
import { useCompact } from '@/lib/use-compact';

import { CadFloor3dLazy } from './CadFloor3dLazy';
import type { ICadFloor3dLink } from './CadFloor3dView';

export interface ICadFloor3dOverlayProps {
  projectId: string;
  /** Параметры показанного листа; `null` - новый этаж ещё грузится. */
  params: ICadViewParams | null;
  /** Общий выбор конструкций и скрытые категории слоёв: общие с планом; нет - 3D живёт сам по себе. */
  link?: ICadFloor3dLink | null;
  /** Рядом с планом: колонка «Здание» убрана, места на неё нет. */
  compact?: boolean;
  onSelectFloor: (floor: CadBuilding3dFloorRead) => void;
  /** Выход в «План», пока этаж грузится (панели вида ещё нет). */
  onExit: () => void;
}

const keyOf = (params: ICadViewParams) => `${params.jobId}:${params.pageIndex}:${params.view}`;

/**
 * Оверлей «3D» поверх холста. Пока новый этаж грузится, оверлей не снимается: колонка «Здание»
 * остаётся на месте, вместо этажа - заглушка; 2D-план под ним не мелькает. На узком экране колонки
 * нет: «Здание» открывается из панели «Вид 3D».
 */
export const CadFloor3dOverlay: FC<ICadFloor3dOverlayProps> = ({
  projectId,
  params,
  link = null,
  compact = false,
  onSelectFloor,
  onExit,
}) => {
  const [last, setLast] = useState<ICadViewParams | null>(params);
  if (params !== null && (last === null || keyOf(last) !== keyOf(params))) setLast(params);
  const current = params ?? last;

  const narrow = useCompact();
  const building = current && (
    <CadBuilding3dLazy
      projectId={projectId}
      current={{ jobId: current.jobId, pageIndex: current.pageIndex, view: current.view }}
      onSelectFloor={onSelectFloor}
    />
  );

  return (
    <div className="absolute inset-0 z-20 flex min-h-0 flex-col bg-bg lg:flex-row">
      {!compact && !narrow && building}
      <div className="relative min-h-0 min-w-0 flex-1">
        {params ? (
          <CadFloor3dLazy
            key={keyOf(params)}
            params={params}
            building={narrow ? building : null}
            {...link}
          />
        ) : (
          <div
            role="status"
            className="absolute inset-0 grid place-items-center bg-bg text-sm text-muted"
          >
            <div className="grid justify-items-center gap-[var(--s-3)]">
              <span>Загружаем этаж…</span>
              <Button onClick={onExit}>План</Button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
