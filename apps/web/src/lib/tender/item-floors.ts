import type { CalcElement, CalcPolyline } from '@quantor/api-client';

/**
 * Линии и приборы для части этажей типового листа: лист один на 2, 4, 6 и 8 этажи, а стояк 2 этажа другой.
 * У такого объекта в расчёте перечислены его этажи (`floors`); без перечня он есть на всех этажах листа.
 */

interface IItems {
  readonly polylines: readonly CalcPolyline[];
  readonly elements: readonly CalcElement[];
}

/** Номер этажа по подписи этажа здания: «К5 · 3 эт. (по листу «3–8 эт.»)» - `3`; не один этаж - `null`. */
export const floorNumberOf = (label: string): string | null => {
  const own = label.split('(')[0] ?? '';
  const match = /(?:^|[\s·])(-?\d{1,3}) эт/.exec(own);
  return match?.[1] ?? null;
};

/** Объекты расчёта на одном этаже. Этаж неизвестен - только общие для всех этажей листа. */
export const itemsOnFloor = <T extends IItems>(layer: T, floor: string | null): T => {
  const here = (item: { readonly floors?: readonly string[] | null }): boolean =>
    !item.floors || (floor !== null && item.floors.includes(floor));
  const polylines = layer.polylines.filter(here);
  const elements = layer.elements.filter(here);
  return polylines.length === layer.polylines.length && elements.length === layer.elements.length
    ? layer
    : { ...layer, polylines, elements };
};
