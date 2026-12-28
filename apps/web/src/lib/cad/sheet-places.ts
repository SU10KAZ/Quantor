import type { CadProjectFloorsRead } from '@quantor/api-client';

import { floorsTitle, sheetKey, worstState } from '@/lib/overview/floor-groups';

import type { SheetState } from './sheet-state';

/**
 * Листы проекта из `GET /cad/floors` по адресу «ревизия + страница»: состояние, название и этажи.
 * Ключи корпусов у «Здания» и у этого ответа могут не совпасть, поэтому стыковка - только по листу.
 */

/** Адрес листа; `page_index` - страница PDF с 0. */
export interface ISheetRef {
  readonly revision_id: string;
  readonly page_index: number;
}

export interface ISheetPlace {
  readonly state: SheetState;
  readonly title: string | null;
  /** «16 этаж», «3–15 этажи, кровля»; этаж листа не определён - `null`. */
  readonly floors: string | null;
}

export type SheetPlaces = ReadonlyMap<string, ISheetPlace>;

export const NO_PLACES: SheetPlaces = new Map();

/** Адрес по номеру листа с 1: так листы называют контуры КР и ключи их видов («12.2»). */
export const sheetRefOfPage = (revisionId: string, page: number): ISheetRef => ({
  revision_id: revisionId,
  page_index: page - 1,
});

export const sheetPlaces = (data: CadProjectFloorsRead | undefined): SheetPlaces => {
  if (data === undefined) return NO_PLACES;
  const levels = data.groups.flatMap(({ floors }) => floors);
  // Один этаж в двух корпусах - одна подпись.
  const labelOf = (key: string): string | null => {
    const own = new Map(
      levels
        .filter(({ sheets }) => sheets.some((sheet) => sheetKey(sheet) === key))
        .map(({ floor, label }) => [floor ?? label, { floor, label }]),
    );
    const sorted = [...own.values()].sort((a, b) => (a.floor ?? Infinity) - (b.floor ?? Infinity));
    return sorted.length > 0 ? floorsTitle(sorted) : null;
  };
  return new Map(
    [...levels.flatMap(({ sheets }) => sheets), ...data.unknown_floor].map((sheet) => {
      const key = sheetKey(sheet);
      return [key, { state: sheet.state, title: sheet.title, floors: labelOf(key) }];
    }),
  );
};

export const placeOf = (places: SheetPlaces, sheet: ISheetRef): ISheetPlace | null =>
  places.get(sheetKey(sheet)) ?? null;

/** Состояние этажа по его листам; хоть один лист не нашёлся - `null`: значок не выдумывается. */
export const floorState = (
  places: SheetPlaces,
  sheets: readonly ISheetRef[],
): SheetState | null => {
  const known = sheets.flatMap((sheet) => placeOf(places, sheet) ?? []);
  return known.length === 0 || known.length < sheets.length ? null : worstState(known);
};
