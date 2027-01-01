'use client';

import { useEffect } from 'react';
import type { ISheetVolume, SheetFrame } from '@/lib/cad/sheet-building';

/** При выборе тома 3D и IFC переходят на одну и ту же доступную сетку.
 * У сборки всего здания нет выбранного тома, её адрес не меняется. */
export function useBuildingFrame(volume: ISheetVolume | null | undefined, preferred: SheetFrame) {
  const available = volume?.storeys;
  const frame = available?.some((item) => item.frame === preferred)
    ? preferred
    : (available?.[0]?.frame ?? preferred);
  const revision = available?.length ? volume?.revisionId : null;
  useEffect(() => {
    if (!revision) return;
    const url = new URL(location.href);
    const selected = url.searchParams.get('volume');
    // Старый ответ не должен менять адрес следующего тома или листа.
    if (!url.pathname.endsWith('/building3d') || (selected && selected !== revision)) return;
    if (!selected && url.searchParams.get('download') !== 'ifc') return;
    if (selected === revision && url.searchParams.get('frame') === frame) return;
    url.searchParams.set('volume', revision);
    url.searchParams.set('frame', frame);
    window.history.replaceState(null, '', url.pathname + url.search + url.hash);
  }, [revision, frame]);
  return frame;
}
