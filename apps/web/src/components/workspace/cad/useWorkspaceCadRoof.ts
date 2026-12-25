'use client';

import { useMemo, useState } from 'react';

import type { ICadFrame, IPageSize } from '@/lib/cad/frame';
import { buildRoofShapes, createRoofPainter, readRoofColors } from '@/lib/cad/roof-painter';
import { useCadRoofRefresh, useCadRoofSheet } from '@/lib/cad/roof-queries';
import type { ICadViewParams } from '@/lib/cad/view-queries';
import { useTheme } from '@/lib/theme';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';

import type { IWorkspaceCadRoof } from './types';

interface IInput {
  /** Родитель вида; `null` - вида нет, запросов нет. */
  readonly params: ICadViewParams | null;
  readonly frame: ICadFrame | null;
  readonly pageSize: IPageSize | null;
  /** Флаг `cad.export` включён и вкладка CAD открывалась хотя бы раз. */
  readonly load: boolean;
  /** Открыт раздел «Кровля»: только на нём участки рисуются на чертеже. */
  readonly open: boolean;
  /**
   * Отпечаток расчёта конструкций на экране: `null` - расчёта нет, `undefined` - ещё неизвестно.
   * Сменился - ведомость кровли посчитана по старому файлу и перечитывается.
   */
  readonly wallsStamp: string | null | undefined;
}

export interface IWorkspaceCadRoofState {
  /** Раздел «Кровля»; `null` - лист не кровля, раздела нет. */
  readonly side: IWorkspaceCadRoof | null;
  /** Слой наложения; `null` - рисовать нечего. `clear` - других рисовальщиков под ним нет. */
  readonly painter: (clear: boolean) => LayerPainter | null;
}

export const useWorkspaceCadRoof = ({
  params,
  frame,
  pageSize,
  load,
  open,
  wallsStamp,
}: IInput): IWorkspaceCadRoofState => {
  const theme = useTheme();
  const colors = useMemo(() => {
    void theme;
    return readRoofColors();
  }, [theme]);

  const enabled = load && params !== null;
  const data = useCadRoofSheet(params, enabled).data ?? null;
  useCadRoofRefresh(params, wallsStamp);

  const scope = params
    ? `${params.revisionId}:${params.jobId}:${params.pageIndex}:${params.view}`
    : null;

  // Выбор участка принадлежит виду: id участков на другом листе означают другое.
  const [picked, setPicked] = useState<{ scope: string | null; id: string | null }>({
    scope,
    id: null,
  });
  const activeAreaId = picked.scope === scope ? picked.id : null;

  const shown = enabled && data !== null && data.is_roof_sheet;
  const shapes = useMemo(
    () => (data && frame && pageSize ? buildRoofShapes(data.areas, frame, pageSize) : []),
    [data, frame, pageSize],
  );
  const painter = useMemo(
    () => (clear: boolean) =>
      shown && open && shapes.length > 0
        ? createRoofPainter({ shapes, colors, activeId: activeAreaId }, { clear })
        : null,
    [shown, open, shapes, colors, activeAreaId],
  );

  const side: IWorkspaceCadRoof | null =
    shown && data !== null && params !== null
      ? {
          data,
          params,
          activeAreaId,
          onSelectArea: (id) => setPicked({ scope, id }),
        }
      : null;

  return { side, painter };
};
