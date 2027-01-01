'use client';

import {
  readCadFacades,
  type CadBuilding3dFloorRead,
  type FacadesRead,
  type FacadeViewRead,
} from '@quantor/api-client';
import { useQueries, type UseQueryResult } from '@tanstack/react-query';
import { useMemo, useState } from 'react';

import type { FacadeKind } from '@/lib/cad/building-kinds';
import { facadeShells, type FacadeShellsByFloor } from '@/lib/cad/facade-shell';
import { facadeKeys } from '@/lib/cad/facades-queries';
import {
  useFacadeBindings,
  useFacadeLegend,
  useFacadesV2Enabled,
} from '@/lib/cad/facades-v2-queries';
import { unwrap } from '@/lib/queries';

export interface IBuildingFacades {
  /** Флаг оболочки фасада включён: группа слоёв видна. */
  readonly available: boolean;
  readonly on: ReadonlySet<FacadeKind>;
  readonly onOn: (next: ReadonlySet<FacadeKind>) => void;
  readonly shells: FacadeShellsByFloor;
  /** Загрузка, отказ или пустой результат; `null` - говорить не о чем. */
  readonly note: string | null;
}

const NOTHING_ON: ReadonlySet<FacadeKind> = new Set();

interface ILoadedViews {
  readonly views: readonly FacadeViewRead[];
  readonly pending: boolean;
  readonly failed: boolean;
}

const combineViews = (results: UseQueryResult<FacadesRead>[]): ILoadedViews => ({
  views: results.flatMap((result) => result.data?.views ?? []),
  pending: results.some((result) => result.isLoading),
  failed: results.some((result) => result.isError),
});

/**
 * Оболочка фасада в просмотрщике. По умолчанию выключена и до первой галочки ничего не запрашивает:
 * ради привязок сервер собирает здание ещё раз. Ревизии с фасадами берутся из легенды отделки проекта:
 * вид файла без условных обозначений в 3D не попадёт.
 */
export const useBuildingFacades = (
  projectId: string,
  floors: readonly CadBuilding3dFloorRead[],
): IBuildingFacades => {
  const available = useFacadesV2Enabled();
  const [on, setOn] = useState(NOTHING_ON);
  const wanted = available && on.size > 0;

  const legend = useFacadeLegend(projectId, null, wanted);
  const bindings = useFacadeBindings(projectId, null, wanted);
  const revisionIds = useMemo(
    () => [...new Set((legend.data ?? []).map((item) => item.revision_id))],
    [legend.data],
  );
  const loaded = useQueries({
    queries: revisionIds.map((revisionId) => ({
      queryKey: facadeKeys.revision(projectId, revisionId),
      enabled: wanted,
      staleTime: 60_000,
      retry: false,
      queryFn: async () =>
        unwrap(
          await readCadFacades({
            throwOnError: true,
            path: { project_id: projectId },
            query: { revision_id: revisionId },
          }),
        ),
    })),
    combine: combineViews,
  });

  const shells = useMemo(
    () => facadeShells(loaded.views, bindings.data ?? [], floors),
    [loaded.views, bindings.data, floors],
  );

  let note: string | null = null;
  if (wanted) {
    if (legend.isError || bindings.isError || loaded.failed) {
      note = 'Фасады загружены не полностью: часть оболочки не показана';
    } else if (legend.isLoading || bindings.isLoading || loaded.pending) {
      note = 'Загружаем фасады…';
    } else if (shells.size === 0) {
      note = 'Элементов фасада, привязанных к этим этажам, нет';
    }
  }
  return { available, on, onOn: setOn, shells, note };
};
