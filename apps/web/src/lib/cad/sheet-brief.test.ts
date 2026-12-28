import type { CadConstructionsRead } from '@quantor/api-client';
import { describe, expect, it, vi } from 'vitest';

import { SHEET_STATUS } from '@/lib/sheet-status';

import { construction, constructionsRead, opening } from './constructions-fixtures';
import {
  amountsCaption,
  assumptionNote,
  constructionRows,
  contoursToggle,
  maskRows,
  maskVolumeNote,
  type IBriefLayers,
} from './sheet-brief';

type Group = CadConstructionsRead['totals'][number];

const group = (patch: Partial<Group>): Group => ({
  kind: 'masonry',
  element: 'construction',
  material: null,
  thickness_mm: 200,
  count: 1,
  length_m: 1,
  wall_area_m2: 1,
  volume_m3: 1,
  ...patch,
});

const wall = (
  id: string,
  thickness: number,
  layers: string[],
  patch: Parameters<typeof construction>[0] | object = {},
) => {
  const base = construction({ id, source_layers: layers, ...patch });
  return { ...base, computed: { ...base.computed, thickness_mm: thickness } };
};

const NAMES = ['01_КЛАДКА_200', '01_КЛАДКА_80', '02_МОНОЛИТ', '03_ДВЕРИ', '04_ОКНА'];

const layers = (hidden: readonly number[] = [], patch: Partial<IBriefLayers> = {}) => ({
  layers: NAMES,
  visibleLayers: new Set(NAMES.map((_, index) => index).filter((index) => !hidden.includes(index))),
  onSetLayersHidden: vi.fn(),
  categories: {
    monolithVertical: true,
    monolithColumn: false,
    slab: true,
    onChange: vi.fn(),
  },
  ...patch,
});

const separate = constructionsRead({
  constructions: [wall('a', 200, ['01_КЛАДКА_200']), wall('b', 80, ['01_КЛАДКА_80'])],
  totals: [
    group({ volume_m3: 28.7 }),
    group({ element: 'lintel', volume_m3: 0.31 }),
    group({ thickness_mm: 80, volume_m3: 4.04 }),
  ],
});

const shared = constructionsRead({
  constructions: [
    wall('a', 250, ['01_КЛАДКА_200']),
    wall('b', 200, ['01_КЛАДКА_200']),
    wall('c', 80, ['01_КЛАДКА_80']),
  ],
  totals: [
    group({ thickness_mm: 200, volume_m3: 28.7 }),
    group({ thickness_mm: 250, volume_m3: 36.3 }),
    group({ thickness_mm: 80, volume_m3: 4 }),
  ],
});

describe('constructionRows', () => {
  it('толщины на разных слоях - отдельные строки, объём с перемычками', () => {
    const state = layers([1]);
    const rows = constructionRows(separate, state, true);
    expect(rows.map((row) => [row.label, row.value, row.toggle?.visibility])).toEqual([
      ['Кладка 200 мм', '29,0 м³', 'shown'],
      ['Кладка 80 мм', '4,0 м³', 'hidden'],
    ]);
    rows[0]?.toggle?.onChange(false);
    expect(state.onSetLayersHidden).toHaveBeenLastCalledWith([0], true);
    rows[1]?.toggle?.onChange(true);
    expect(state.onSetLayersHidden).toHaveBeenLastCalledWith([1], false);
  });

  it('толщины на общем слое - одна строка с одним глазом и составом', () => {
    const rows = constructionRows(shared, layers(), true);
    expect(rows.map((row) => row.label)).toEqual(['Кладка', 'Кладка 80 мм']);
    expect(rows[0]).toMatchObject({ value: '65,0 м³', name: 'кладка 250 мм, 200 мм' });
    expect(rows[0]?.lines.map((line) => [line.label, line.value])).toEqual([
      ['250 мм', '36,3 м³'],
      ['200 мм', '28,7 м³'],
    ]);
  });

  it('конструкция на двух слоях связывает их; скрыт один - состояние частичное', () => {
    const data = constructionsRead({
      constructions: [wall('a', 200, ['01_КЛАДКА_200', '01_КЛАДКА_80'])],
      totals: [group({})],
    });
    expect(constructionRows(data, layers([1]), true)[0]?.toggle?.visibility).toBe('mixed');
  });

  it('мелкий объём не округляется до нуля', () => {
    const data = constructionsRead({
      constructions: [wall('a', 200, ['01_КЛАДКА_200'])],
      totals: [group({ volume_m3: 0.034 })],
    });
    expect(constructionRows(data, layers(), true)[0]?.value).toBe('0,034 м³');
  });

  it('непосчитанное не пропадает и нулём не становится', () => {
    const base = wall('n', 200, ['01_КЛАДКА_200']);
    const data = constructionsRead({
      constructions: [
        {
          ...base,
          thickness_nominal_mm: null,
          computed: { ...base.computed, status: 'thickness_check', volume_m3: null },
        },
      ],
    });
    const [row] = constructionRows(data, layers(), true);
    expect(row).toMatchObject({ label: 'Кладка без толщины', value: '1 шт.' });
  });

  it('монолит на листе АР - «по КР», на другом листе - объём движка', () => {
    const data = constructionsRead({
      constructions: [
        construction({ id: 'm', kind: 'monolith_wall', source_layers: ['02_МОНОЛИТ'] }),
        construction({ id: 'k', kind: 'monolith_column', source_layers: ['02_МОНОЛИТ'] }),
        construction({ id: 's', kind: 'floor_slab', source_layers: [] }),
      ],
      totals: [
        group({ kind: 'monolith_wall', volume_m3: 40.2 }),
        group({ kind: 'monolith_column', volume_m3: 3 }),
        group({ kind: 'floor_slab', volume_m3: null }),
      ],
    });
    const state = layers();
    expect(constructionRows(data, state, true).map((row) => row.value)).toEqual([
      'по КР',
      'по КР',
      'по КР',
    ]);
    const rows = constructionRows(data, state, false);
    expect(rows.map((row) => [row.label, row.value, row.toggle?.visibility])).toEqual([
      ['Монолит, стены', '40,2 м³', 'shown'],
      ['Монолит, колонны', '3,0 м³', 'hidden'],
      ['Плита перекрытия', 'нет объёма', 'shown'],
    ]);
    rows[1]?.toggle?.onChange(true);
    expect(state.categories?.onChange).toHaveBeenCalledWith('monolith_column', true);
  });

  it('монолит, скрытый строкой «Контуры», возвращается своим слоем', () => {
    const data = constructionsRead({
      constructions: [construction({ id: 'm', kind: 'monolith_wall' })],
    });
    const state = layers([2]);
    const [row] = constructionRows(data, state, true);
    expect(row?.toggle?.visibility).toBe('hidden');
    row?.toggle?.onChange(true);
    expect(state.onSetLayersHidden).toHaveBeenCalledWith([2], false);
    expect(state.categories?.onChange).not.toHaveBeenCalled();
  });

  it('высота и толщина плиты допущением названы; на листе АР монолит не в счёт', () => {
    const { heights } = constructionsRead();
    const data = constructionsRead({
      heights: { ...heights, wall_height_source: 'assumption' },
      totals: [group({}), group({ kind: 'floor_slab' })],
    });
    expect(assumptionNote(data, true)).toBe('Принято допущением: высота стен 2,80 м');
    expect(assumptionNote(data, false)).toBe(
      'Принято допущением: высота стен 2,80 м, толщина плиты 0,20 м',
    );
    expect(assumptionNote(constructionsRead({ totals: [group({})] }), true)).toBeNull();
    const onlyMonolith = { ...data, totals: [group({ kind: 'monolith_wall' })] };
    expect(assumptionNote(onlyMonolith, true)).toBeNull();
  });

  it('перегородка ГКЛ - в м²; двери и окна - поштучно', () => {
    const data = constructionsRead({
      constructions: [{ ...wall('f', 100, ['01_КЛАДКА_80']), kind: 'frame_partition' }],
      totals: [
        group({ kind: 'frame_partition', thickness_mm: 100, volume_m3: null, wall_area_m2: 224.1 }),
      ],
      openings: [
        opening({ id: 'd1' }),
        opening({ id: 'd2' }),
        opening({ id: 'o', kind: 'window' }),
      ],
    });
    const rows = constructionRows(data, layers([], { only3d: true }), true);
    expect(rows.map((row) => [row.label, row.value])).toEqual([
      ['Перегородка ГКЛ 100 мм', '224,1 м²'],
      ['Двери', '2 шт.'],
      ['Окна', '1 шт.'],
    ]);
    // Окон в 3D своим слоем не скрыть: строка есть, глаз не работает.
    expect(rows.map((row) => row.toggle?.disabled ?? false)).toEqual([false, false, true]);
  });

  it('слоёв на листе нет: количества остаются, скрывать нечего', () => {
    const rows = constructionRows(separate, null, true);
    expect(rows.map((row) => row.toggle)).toEqual([null, null]);
    expect(contoursToggle(null)).toBeNull();
    expect(
      contoursToggle(layers([], { layers: [], categories: null, onContoursVisible: vi.fn() })),
    ).toBeNull();
  });

  it('«Контуры»: скрыта часть - нажатие прячет остальное, всё скрыто - возвращает', () => {
    const onContoursVisible = vi.fn();
    const some = contoursToggle(layers([0], { onContoursVisible }));
    expect(some?.visibility).toBe('mixed');
    some?.onChange(false);
    expect(onContoursVisible).toHaveBeenLastCalledWith(false);

    const none = contoursToggle(
      layers([0, 1, 2, 3, 4], {
        onContoursVisible,
        categories: {
          monolithVertical: false,
          monolithColumn: false,
          slab: false,
          onChange: vi.fn(),
        },
      }),
    );
    expect(none?.visibility).toBe('hidden');
    none?.onChange(true);
    expect(onContoursVisible).toHaveBeenLastCalledWith(true);
  });

  it('плита входит в «Контуры»: слои скрыты, а она видна - скрыто не всё', () => {
    const slab = constructionsRead({
      constructions: [{ ...wall('s', 200, []), kind: 'floor_slab' }],
    });
    const state = (shown: boolean) =>
      layers([0, 1, 2, 3, 4], {
        onContoursVisible: vi.fn(),
        categories: {
          monolithVertical: false,
          monolithColumn: false,
          slab: shown,
          onChange: vi.fn(),
        },
      });
    expect(contoursToggle(state(true), slab)?.visibility).toBe('mixed');
    expect(contoursToggle(state(false), slab)?.visibility).toBe('hidden');
    // Плиты на листе нет: её строка ничего не решает.
    expect(contoursToggle(state(true), separate)?.visibility).toBe('hidden');
  });
});

describe('maskRows', () => {
  const spec = (key: string, layer: 'slab' | 'wall', count: number, areaM2: number | null) => ({
    key,
    label: key === 'wall' ? 'Стены' : key === 'core_candidate' ? 'Стены у проёмов' : 'Плиты',
    swatch: 'currentColor',
    count,
    areaM2,
    layer,
  });

  it('классы одного слоя - одна строка, площадь только там, где её дал движок', () => {
    const toggle = vi.fn();
    const rows = maskRows(
      [
        spec('slab', 'slab', 2, 612.45),
        spec('wall', 'wall', 18, null),
        spec('core_candidate', 'wall', 3, null),
      ],
      { slab: true, wall: false },
      toggle,
      false,
    );
    expect(rows.map((row) => [row.label, row.value, row.toggle?.visibility])).toEqual([
      ['Плиты', '612,5 м², 2 шт.', 'shown'],
      ['Стены, стены у проёмов', null, 'hidden'],
    ]);
    expect(rows[1]?.lines.map((line) => line.value)).toEqual(['18 шт.', '3 шт.']);
    rows[1]?.toggle?.onChange(true);
    expect(toggle).toHaveBeenCalledWith('wall');
  });

  it('почему кубов нет - словами', () => {
    expect(maskVolumeNote({ scale_confirmed: false }, false)).toContain(
      'Масштаб листа не подтверждён',
    );
    expect(maskVolumeNote({ scale_confirmed: true }, false)).toContain('только число контуров');
    expect(maskVolumeNote({ scale_confirmed: true }, true)).toContain('м³ не посчитаны');
  });
});

it('непринятый лист подписан, принятый - нет', () => {
  expect(amountsCaption(SHEET_STATUS.reviewed)).toBeNull();
  expect(amountsCaption(SHEET_STATUS.review)).toBe('на проверке');
  expect(amountsCaption(SHEET_STATUS.running)).toBe('прежний расчёт');
  expect(amountsCaption(SHEET_STATUS.rest)).toBe('лист не принят');
  expect(amountsCaption(null)).toBeNull();
  // Лист принят, но по ссылке открыт прежний прогон: принимали не эти числа.
  expect(amountsCaption(SHEET_STATUS.reviewed, true)).toBe('прежний расчёт');
});
