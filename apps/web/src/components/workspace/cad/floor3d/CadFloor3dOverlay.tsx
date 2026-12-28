'use client';

import Link from 'next/link';
import type { FC } from 'react';

import { Button } from '@/components/ui';
import type { ICadViewParams } from '@/lib/cad/view-queries';

import { CadFloor3dLazy } from './CadFloor3dLazy';
import type { ICadFloor3dLink } from './CadFloor3dView';

export interface ICadFloor3dOverlayProps {
  projectId: string;
  /** Параметры показанного листа; `null` - новый этаж ещё грузится. */
  params: ICadViewParams | null;
  /** Общий выбор конструкций и скрытые категории слоёв: общие с планом; нет - 3D живёт сам по себе. */
  link?: ICadFloor3dLink | null;
  /** Выход в «План», пока этаж грузится (панели вида ещё нет). */
  onExit: () => void;
}

const keyOf = (params: ICadViewParams) => `${params.jobId}:${params.pageIndex}:${params.view}`;

/** 3D текущего листа. Общая модель КР открывается отдельно, сохраняя черновик листа. */
export const CadFloor3dOverlay: FC<ICadFloor3dOverlayProps> = ({
  projectId,
  params,
  link = null,
  onExit,
}) => {
  return (
    <div className="absolute inset-0 z-20 flex min-h-0 flex-col bg-bg lg:flex-row">
      <div className="relative min-h-0 min-w-0 flex-1">
        {params ? (
          <CadFloor3dLazy
            key={keyOf(params)}
            params={params}
            building={
              <Link
                href={'/projects/' + projectId + '/building3d'}
                prefetch={false}
                target="_blank"
                rel="noopener"
                className="inline-flex min-h-[44px] shrink-0 items-center px-3 text-sm text-accent"
              >
                Здание КР ↗
              </Link>
            }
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
