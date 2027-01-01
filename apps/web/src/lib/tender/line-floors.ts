import type { CadBuilding3dFloorRead } from '@quantor/api-client';

import { floorKey } from '@/lib/cad/building3d-geometry';

import type { ICalcStorey } from './calc-line';
import { placementOf } from './floor3d';

/** Этажи для линии расчёта: куда её можно продолжить и чем этаж стыкуется. */

/** Этажи ближе этого - один уровень, мм. */
const LEVEL_MM = 500;

/** Отметка или место этажа неизвестны - ни с чем не стыкуется. */
export const stitchable = (floor: CadBuilding3dFloorRead): boolean =>
  floor.elevation_known && floor.alignment !== 'none';

export const storeyOf = (floor: CadBuilding3dFloorRead): ICalcStorey | undefined =>
  stitchable(floor)
    ? {
        floorZMm: floor.floor_z_mm,
        slabBottomMm: floor.base_z_mm - floor.slab_thickness_mm,
        placement: placementOf(floor),
      }
    : undefined;

/**
 * Следующие этажи для загрузки: уровни линии и соседние с ними (выше и ниже), кроме уже взятых.
 * `floors` - этажи расчёта по всему зданию, `reached` - этажи, куда линия уже дошла.
 */
export const nextFloors = (
  floors: readonly CadBuilding3dFloorRead[],
  reached: ReadonlySet<string>,
  taken: ReadonlySet<string>,
): CadBuilding3dFloorRead[] => {
  const sorted = floors.filter(stitchable).sort((a, b) => a.floor_z_mm - b.floor_z_mm);
  const levels = new Map<string, number>();
  let level = 0;
  sorted.forEach((floor, i) => {
    const below = sorted[i - 1];
    if (below !== undefined && floor.floor_z_mm - below.floor_z_mm > LEVEL_MM) level += 1;
    levels.set(floorKey(floor), level);
  });
  const near = new Set<number>();
  for (const key of reached) {
    const at = levels.get(key);
    if (at !== undefined) for (const step of [-1, 0, 1]) near.add(at + step);
  }
  return sorted.filter((floor) => {
    const key = floorKey(floor);
    return !taken.has(key) && near.has(levels.get(key) ?? Number.NaN);
  });
};
