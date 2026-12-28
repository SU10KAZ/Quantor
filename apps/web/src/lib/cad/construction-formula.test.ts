import type { CadConstructionRead } from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import { constructionBrief, constructionFormula } from './construction-formula';
import { construction, opening } from './constructions-fixtures';

type Computed = CadConstructionRead['computed'];

const wall = (
  computed: Partial<Computed>,
  patch: Partial<CadConstructionRead> = {},
): CadConstructionRead => {
  const base = construction({ id: 'w' });
  return { ...base, ...patch, computed: { ...base.computed, ...computed } };
};

const round = (value: number, digits: number) => Number(value.toFixed(digits));

/** Стена, посчитанная как движок: длина без проёмов, дверь - от чистого пола. */
const wallWithDoors = (
  fullM: number,
  heightMm: number,
  thicknessMm: number,
  doors: readonly { width: number; height: number }[],
  floorMm = 0,
  patch: Partial<CadConstructionRead> = {},
) => {
  const width = doors.reduce((sum, door) => sum + door.width / 1000, 0);
  const cut = doors.reduce((sum, door) => sum + (door.width * (door.height + floorMm)) / 1e6, 0);
  const area = (fullM * heightMm) / 1000 - cut;
  return {
    item: wall(
      {
        length_m: round(fullM - width, 3),
        height_mm: heightMm,
        thickness_mm: thicknessMm,
        wall_area_m2: round(area, 3),
        volume_m3: patch.kind === 'frame_partition' ? null : round((area * thicknessMm) / 1000, 4),
      },
      patch,
    ),
    openings: doors.map((door, index) =>
      opening({
        id: `d${index}`,
        host_id: 'w',
        width_mm: door.width,
        door_height_mm: door.height,
      }),
    ),
  };
};

/** Пересчёт показанной строки: то, что человек сделает на калькуляторе. */
const calculate = (text: string): number => {
  const plain = text.replaceAll(',', '.');
  const [, inner = plain, depth = '1'] = /^\((.+)\) × (.+)$/.exec(plain) ?? [];
  const [first = '', ...cuts] = inner.split(' − ');
  const gross = first.split(' × ').reduce((product, part) => product * Number(part), 1);
  return cuts.reduce((rest, cut) => rest - Number(cut), gross) * Number(depth);
};

describe('constructionFormula', () => {
  it('стена без проёмов: длина × высота × толщина', () => {
    const item = wall({
      length_m: 8.216,
      height_mm: 3100,
      thickness_mm: 250,
      wall_area_m2: 25.47,
      volume_m3: 6.3674,
    });
    expect(constructionFormula(item, [])?.text).toBe('8,22 × 3,10 × 0,25');
  });

  it('дверь вычитается: длина в формуле - вместе с проёмом', () => {
    const { item, openings } = wallWithDoors(5.8, 2800, 200, [{ width: 900, height: 2100 }]);
    const formula = constructionFormula(item, openings);
    expect(formula?.text).toBe('(5,80 × 2,80 − 1,89) × 0,20');
    expect(formula?.floorMm).toBe(0);
    expect(calculate(formula?.text ?? '')).toBeCloseTo(2.87, 2);
  });

  it('дверь от чистого пола: вычет больше полотна, и причина названа', () => {
    const { item, openings } = wallWithDoors(14.76, 3100, 250, [{ width: 950, height: 2100 }], 100);
    const formula = constructionFormula(item, openings);
    expect(formula?.text).toBe('(14,76 × 3,10 − 2,09) × 0,25');
    expect(formula?.floorMm).toBe(100);
    const facts = constructionBrief(item, openings).facts;
    expect(facts.find((fact) => fact.label === 'Дверь 950×2100')).toEqual({
      label: 'Дверь 950×2100',
      value: '−2,09 м²',
      note: 'от плиты, пол 100 мм',
    });
  });

  it('несколько проёмов: одинаковые двери собраны, разные вычитаются отдельно', () => {
    const { item, openings } = wallWithDoors(
      22.08,
      3100,
      250,
      [
        { width: 1450, height: 2100 },
        { width: 1450, height: 2100 },
        { width: 1050, height: 2100 },
      ],
      100,
    );
    const formula = constructionFormula(item, openings);
    expect(formula?.text).toBe('(22,08 × 3,10 − 6,38 − 2,31) × 0,25');
    expect(formula?.doors.map((door) => door.count)).toEqual([2, 1]);
    expect(calculate(formula?.text ?? '')).toBeCloseTo(item.computed.volume_m3 ?? 0, 2);
  });

  it('косая стена: длина не круглая, сошлось только на трёх знаках', () => {
    const item = wall({
      length_m: 0.747,
      height_mm: 2795,
      thickness_mm: 80,
      wall_area_m2: 2.088,
      volume_m3: 0.167,
    });
    const formula = constructionFormula(item, []);
    expect(formula?.text).toBe('0,747 × 2,795 × 0,08');
    expect(round(calculate(formula?.text ?? ''), 3)).toBe(0.167);
  });

  it('окно или разрыв вместо двери: площадь движка × толщина', () => {
    const { item } = wallWithDoors(14.76, 3100, 250, [{ width: 1500, height: 1600 }]);
    const window = opening({ id: 'o', host_id: 'w', kind: 'window', width_mm: 1500 });
    expect(constructionFormula(item, [window])?.basis).toBe('area');
    expect(constructionFormula(item, [window])?.text).toBe('43,36 × 0,25');
    // О проёмах сервер ничего не сказал - формула не выдумывает вычет.
    expect(constructionFormula(item, [])?.basis).toBe('area');
  });

  it('монолитная перемычка: площадь × толщина больше объёма - формулы нет, данные есть', () => {
    const { item, openings } = wallWithDoors(5.8, 2800, 200, [{ width: 900, height: 2100 }]);
    const withLintel = { ...item, computed: { ...item.computed, volume_m3: 2.7 } };
    const brief = constructionBrief(withLintel, openings);
    expect(brief.formula).toBeNull();
    expect(brief.total).toEqual({ value: '2,70', unit: 'м³' });
    expect(brief.facts.map((fact) => fact.label)).toEqual([
      'Длина без проёмов',
      'Высота',
      'Толщина',
      'Двери в стене',
    ]);
  });

  it('перегородка ГКЛ меряется площадью: толщины в формуле нет', () => {
    const { item, openings } = wallWithDoors(4, 3000, 100, [{ width: 900, height: 2100 }], 0, {
      kind: 'frame_partition',
    });
    const brief = constructionBrief(item, openings);
    expect(brief.total).toEqual({ value: '10,11', unit: 'м²' });
    expect(brief.formula).toBe('4,00 × 3,00 − 1,89');
  });

  it('плита: площадь без отверстий × толщина', () => {
    const slab = wall(
      {
        length_m: null,
        height_mm: null,
        wall_area_m2: null,
        area_m2: 612.4,
        thickness_mm: 200,
        volume_m3: 122.48,
      },
      { kind: 'floor_slab' },
    );
    const brief = constructionBrief(slab, []);
    expect(brief.title).toBe('Плита перекрытия');
    expect(brief.formula).toBe('612,40 × 0,20');
    expect(brief.facts[0]).toEqual({
      label: 'Площадь без отверстий',
      value: '612,40 м²',
      note: null,
    });
  });

  it('колонна у двери: длины с проёмом у сечения нет', () => {
    const { item, openings } = wallWithDoors(1.5, 3000, 300, [{ width: 900, height: 2100 }], 0, {
      kind: 'monolith_column',
    });
    expect(constructionFormula(item, openings)?.basis).toBe('area');
  });

  it('вычет не похож на дверь: множители не подгоняются', () => {
    const { item, openings } = wallWithDoors(5.8, 2800, 200, [{ width: 900, height: 2100 }], 500);
    const formula = constructionFormula(item, openings);
    expect(formula?.basis).toBe('area');
    expect(formula?.doors).toEqual([]);
  });

  it('нет высоты: объёма нет, причина названа', () => {
    const item = wall({
      status: 'height_missing',
      height_mm: null,
      wall_area_m2: null,
      volume_m3: null,
    });
    const brief = constructionBrief(item, []);
    expect(brief.total).toBeNull();
    expect(brief.formula).toBeNull();
    expect(brief.missing).toBe('Объём не посчитан: нет высоты');
    expect(brief.facts.map((fact) => fact.value)).toEqual(['5,00 м', '0,12 м']);
  });

  it('высота принята допущением - это видно', () => {
    const item = wall({
      sources: { door_height: null, height: 'assumption', thickness: 'observed' },
    });
    expect(
      constructionBrief(item, []).facts.find((fact) => fact.label === 'Высота')?.note,
    ).toBeTruthy();
  });
});
