import type { IBuildingCalcItem } from './building-calc-layer';
import type { TenderObject } from './info';
import { itemsOnFloor } from './item-floors';

/**
 * «Сколько сети отнимают у потолка» (ADR-0080): зоны этажа по включённым расчётам. Низ потолка -
 * самая низкая точка сетей зоны.
 */

export interface ICeilingRow {
  readonly calcId: string;
  readonly title: string;
  readonly system: string;
  /** Сколько расчёт занимает под плитой, мм. */
  readonly takesMm: number;
  readonly slabMm: number;
  readonly lowMm: number;
  readonly note: string | null;
  /** Объект, дающий низшую точку; `null` - не назван или его нет на этаже. */
  readonly object: { readonly kind: TenderObject['kind']; readonly id: string } | null;
}

export interface ICeilingZone {
  readonly zone: string;
  readonly rows: readonly ICeilingRow[];
  /** Примечание, одинаковое у всех строк: показывается один раз на зону. */
  readonly note: string | null;
  /** По строке с самой низкой точкой. */
  readonly slabMm: number;
  readonly lowMm: number;
}

/** `items` - расчёты одного этажа; `floor` - номер этажа для объектов части этажей типового листа. */
export const ceilingZones = (
  items: readonly IBuildingCalcItem[],
  floor: string | null,
): ICeilingZone[] => {
  const zones = new Map<string, ICeilingRow[]>();
  for (const { layer } of items) {
    if (!layer.ceilings?.length) continue;
    const here = itemsOnFloor(layer, floor);
    for (const ceiling of layer.ceilings) {
      const id = ceiling.object_id ?? null;
      const kind =
        id === null
          ? null
          : here.polylines.some((item) => item.id === id)
            ? 'polyline'
            : here.elements.some((item) => item.id === id)
              ? 'element'
              : null;
      const row: ICeilingRow = {
        calcId: layer.calc_id,
        title: layer.title,
        system: layer.system,
        takesMm: ceiling.slab_mm - ceiling.low_mm,
        slabMm: ceiling.slab_mm,
        lowMm: ceiling.low_mm,
        note: ceiling.note ?? null,
        object: id !== null && kind !== null ? { kind, id } : null,
      };
      const rows = zones.get(ceiling.zone);
      if (rows) rows.push(row);
      else zones.set(ceiling.zone, [row]);
    }
  }
  return [...zones].map(([zone, rows]) => {
    const lowest = rows.reduce((a, b) => (b.lowMm < a.lowMm ? b : a));
    const common = rows.length > 1 && rows.every((row) => row.note === lowest.note);
    return {
      zone,
      rows: common ? rows.map((row) => ({ ...row, note: null })) : rows,
      note: common ? lowest.note : null,
      slabMm: lowest.slabMm,
      lowMm: lowest.lowMm,
    };
  });
};
