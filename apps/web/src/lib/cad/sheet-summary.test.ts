import type { CadConstructionsRead } from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import { construction, constructionsRead, opening } from './constructions-fixtures';
import { sheetAttention, sheetSums } from './sheet-summary';

/** Итог листа: объёмы по видам конструкций, проёмы поштучно и строки «требует внимания». */

type Group = CadConstructionsRead['totals'][number];

const group = (patch: Partial<Group>): Group => ({
  kind: 'masonry',
  element: 'construction',
  material: null,
  thickness_mm: 120,
  count: 1,
  length_m: 1,
  wall_area_m2: 1,
  volume_m3: 1,
  ...patch,
});

describe('sheetSums', () => {
  it('кладка с перемычками, монолит, ГКЛ и плита считаются раздельно', () => {
    const data = constructionsRead({
      totals: [
        group({ volume_m3: 2.5 }),
        group({ element: 'lintel', volume_m3: 0.25 }),
        group({ kind: 'monolith_wall', volume_m3: 4 }),
        group({ kind: 'monolith_column', volume_m3: 1 }),
        group({ kind: 'frame_partition', volume_m3: null, wall_area_m2: 12 }),
        group({ kind: 'floor_slab', volume_m3: 30 }),
      ],
    });
    expect(sheetSums(data).map((row) => [row.label, row.value, row.unit])).toEqual([
      ['Кладка', 2.75, 'м³'],
      ['Монолит, для сверки с КР', 5, 'м³'],
      ['Перегородки ГКЛ', 12, 'м²'],
      ['Плита перекрытия', 30, 'м³'],
    ]);
  });

  it('двери и окна - поштучно по виду проёма', () => {
    const data = constructionsRead({
      openings: [
        opening({ id: 'd1' }),
        opening({ id: 'd2' }),
        opening({ id: 'w1', kind: 'window' }),
      ],
    });
    expect(sheetSums(data)).toEqual([
      { label: 'Двери', value: 2, unit: 'шт.', digits: 0 },
      { label: 'Окна', value: 1, unit: 'шт.', digits: 0 },
    ]);
  });

  it('чего на листе нет, того нет и в итоге: нулевых строк не бывает', () => {
    expect(sheetSums(constructionsRead())).toEqual([]);
    expect(sheetSums(constructionsRead({ openings: [opening({ id: 'd' })] }))).toEqual([
      { label: 'Двери', value: 1, unit: 'шт.', digits: 0 },
    ]);
    // Плита без объёма строки не даёт.
    expect(
      sheetSums(constructionsRead({ totals: [group({ kind: 'floor_slab', volume_m3: null })] })),
    ).toEqual([]);
  });
});

describe('sheetAttention', () => {
  it('только непустые строки; у строк по конструкциям - их идентификаторы', () => {
    const base = construction({ id: 'x' });
    const data = constructionsRead({
      constructions: [
        construction({ id: 'a', computed: { ...base.computed, status: 'thickness_check' } }),
        construction({ id: 'b', computed: { ...base.computed, warnings: ['material_check'] } }),
      ],
      summary: {
        ...constructionsRead().summary,
        thickness_check_count: 1,
        door_openings_without_host: 3,
      },
    });
    expect(sheetAttention(data)).toEqual([
      { key: 'status:thickness_check', label: 'Толщина не определена', count: 1, ids: ['a'] },
      { key: 'status:material_check', label: 'Проверить материал', count: 1, ids: ['b'] },
      { key: 'doors', label: 'Двери без стены', count: 3, ids: [] },
    ]);
  });

  it('вопросов нет - пусто', () => {
    expect(sheetAttention(constructionsRead())).toEqual([]);
  });
});
