import { describe, expect, it } from 'vitest';

import { ceilingZones } from './ceiling';
import { layer, polyline } from './fixtures';

const calc = (id: string, low: number, object?: string, note: string | null = null) => ({
  floorKey: 'f',
  layer: layer({
    calc_id: id,
    title: id,
    polylines: [polyline({ id: `${id}-line` })],
    ceilings: [{ zone: 'МОП', slab_mm: 2800, low_mm: low, object_id: object ?? null, note }],
  }),
});

describe('сводка по потолку', () => {
  it('по зоне: что занимает каждый расчёт и низшая точка', () => {
    const [zone, ...rest] = ceilingZones(
      [calc('a', 2600, 'a-line'), calc('b', 2450, 'нет такого')],
      null,
    );
    expect(rest).toEqual([]);
    expect([zone?.zone, zone?.slabMm, zone?.lowMm]).toEqual(['МОП', 2800, 2450]);
    expect(zone?.rows.map((row) => row.takesMm)).toEqual([200, 350]);
    expect(zone?.rows.map((row) => row.object)).toEqual([{ kind: 'polyline', id: 'a-line' }, null]);
  });

  it('одинаковое примечание строк уходит в зону, разные остаются у строк', () => {
    const [same] = ceilingZones(
      [calc('a', 2600, undefined, 'потолок принят'), calc('b', 2450, undefined, 'потолок принят')],
      null,
    );
    expect([same?.note, same?.rows.map((row) => row.note)]).toEqual([
      'потолок принят',
      [null, null],
    ]);
    const [mixed] = ceilingZones([calc('a', 2600, undefined, 'своё'), calc('b', 2450)], null);
    expect([mixed?.note, mixed?.rows.map((row) => row.note)]).toEqual([null, ['своё', null]]);
  });

  it('нет данных - нет зон', () => {
    expect(ceilingZones([{ floorKey: 'f', layer: layer() }], null)).toEqual([]);
  });
});
