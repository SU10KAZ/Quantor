import type { CadBuilding3dFloorRead } from '@quantor/api-client';

import { viewKeyOf } from '@/lib/tender/view-key';

import { floorKey } from './building3d-geometry';

/**
 * Параметры адреса «Здания» по ссылке на вид базы (`view_key`): выбранный этаж в детальном 3D.
 * Этажа с таким видом нет - `view_key` просто убирается.
 */
export const viewKeyParams = (
  search: string,
  floors: readonly CadBuilding3dFloorRead[],
  viewKey: string,
): URLSearchParams => {
  const params = new URLSearchParams(search);
  params.delete('view_key');
  const wanted = viewKey.toLowerCase();
  const found = floors.filter(
    (item) => viewKeyOf(item.revision_id, item.page_index, item.view).toLowerCase() === wanted,
  );
  // Сам лист важнее его копии на другом этаже (`typical_of`).
  const floor = found.find((item) => (item.typical_of ?? null) === null) ?? found[0];
  if (floor === undefined) return params;
  if (floor.group_key) params.set('group', floor.group_key);
  else params.delete('group');
  params.set('floor', floorKey(floor));
  params.set('detail', '1');
  return params;
};
