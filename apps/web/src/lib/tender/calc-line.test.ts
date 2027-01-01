import { describe, expect, it } from 'vitest';

import {
  calcLineOf,
  floorsText,
  lineKeyOf,
  lineRootOf,
  partialOf,
  routeOf,
  type ICalcLineItem,
} from './calc-line';
import { polyline } from './fixtures';

const NOTE = 'К4.РП1-2: ВРУ-К4, панель 4РП1 → Освещение МОП; кабель ВВГ';

const cable = (id: string, meters: number, patch: Parameters<typeof polyline>[0] = {}) =>
  polyline({
    id,
    kind: 'cable',
    pts: [
      [0, 0, 0],
      [meters * 1000, 0, 0],
    ],
    ...patch,
  });

describe('линия расчёта целиком', () => {
  it('корень номера и ключ: кабель и труба - одна линия, лоток - своя', () => {
    expect(lineRootOf('К4.РП1-2~т')).toBe('К4.РП1-2');
    expect(lineKeyOf(cable('A~2', 1))).toBe(lineKeyOf(cable('A~т', 1, { kind: 'pipe' })));
    expect(lineKeyOf(cable('A', 1, { kind: 'tray' }))).not.toBe(lineKeyOf(cable('A', 1)));
    expect(lineKeyOf(cable('A', 1, { kind: 'route' }))).toBeNull();
  });

  it('откуда и куда - только из примечания со своим номером и стрелкой', () => {
    expect(routeOf(NOTE, 'К4.РП1-2')).toEqual({
      from: 'ВРУ-К4, панель 4РП1',
      to: 'Освещение МОП',
    });
    expect(routeOf(NOTE, 'К4.РП1-3')).toBeNull();
    expect(routeOf('К4.РП1-2: по коридору; → не то', 'К4.РП1-2')).toBeNull();
    expect(routeOf('К4.РП1-2: A → B → C', 'К4.РП1-2')).toBeNull();
    expect(routeOf(null, 'К4.РП1-2')).toBeNull();
  });

  it('перечень этажей', () => {
    expect(floorsText(['10', '-1', '1', '2', '3', '4', '5', '6', '7', '8', '9'])).toBe('−1…10');
    expect(floorsText(['2', '6', '4', '5', '9', '10'])).toBe('2, 4…6, 9, 10');
    expect(floorsText(['1', '-1'])).toBe('−1, 1');
    expect(floorsText(['3'], 2)).toBe('3, ещё без номера: 2');
    expect(floorsText([], 1)).toBe('без номера: 1');
  });
});

type Point = [number, number, number];

const path = (id: string, ...pts: Point[]) => polyline({ id, kind: 'cable', pts });

/** Этаж высотой 3 м с плитой 200 мм: чистый пол этажа `n` - `3000 * n`. */
const storey = (
  n: number,
  polylines: ReturnType<typeof cable>[],
  patch: Partial<ICalcLineItem> = {},
): ICalcLineItem => ({
  floorKey: `f${n}`,
  floor: String(n),
  storey: {
    floorZMm: 3000 * n,
    slabBottomMm: 3000 * n - 300,
    placement: { offsetMm: [0, 0], rotationDeg: 0 },
  },
  layer: { calc_id: 'c1', polylines },
  ...patch,
});

const summary = (items: ICalcLineItem[], at = 0, piece = 0) => {
  const item = items[at];
  const line = item?.layer.polylines[piece];
  if (!item || !line) throw new Error('нет куска');
  return calcLineOf(items, 'c1', item.floorKey, line);
};

/** Два куска на соседних этажах: верх нижнего на `top` от пола, низ верхнего - на `bottom`. */
const pair = (top: number, bottom = 0, shift = 0, kind: 'cable' | 'tray' = 'tray') => [
  storey(1, [{ ...path('A', [0, 0, 0], [0, 0, top]), kind }]),
  storey(2, [{ ...path('A', [shift, 0, bottom], [shift, 0, 2000]), kind }]),
];

const joins = (items: ICalcLineItem[]): boolean => summary(items)?.floors === '1, 2';

describe('связность кусков по стыкам', () => {
  it('типовой лист: квартирная линия без подъёма остаётся на своём этаже', () => {
    const lines = [path('К1-1', [0, 0, 2900], [20000, 0, 2900])];
    const items = [3, 4, 5, 6, 7, 8].map((n) => storey(n, lines, { partial: 'hidden' }));
    expect(summary(items, 2)).toMatchObject({ single: true, totalM: 20, floors: '5' });
  });

  it('стояк с −1 по 10 этаж - линия целиком', () => {
    const riser = path('К4.РП1-2', [0, 0, 0], [0, 0, 3000]);
    const feed = path('К4.РП1-2~п', [-31500, 0, 0], [0, 0, 0]);
    const below = storey(-1, [riser, feed], {
      storey: {
        floorZMm: 0,
        slabBottomMm: -300,
        placement: { offsetMm: [0, 0], rotationDeg: 0 },
      },
    });
    const above = Array.from({ length: 10 }, (_, i) => storey(i + 1, [riser]));
    expect(summary([below, ...above], 5)).toMatchObject({ totalM: 64.5, floors: '−1…10' });
  });

  it('спуски 2700→100 типовых этажей не соединяются: кабель в плите непрерывен', () => {
    const drop = [path('К-1', [0, 0, 2700], [0, 0, 100])];
    const items = [3, 4, 5].map((n) => storey(n, drop));
    expect(summary(items, 1)).toBeNull();
    expect(joins(pair(2600, 0, 0, 'cable'))).toBe(false);
    expect(joins(pair(3000, 0, 0, 'cable'))).toBe(true);
  });

  it('этажи без места (нет отметки или совмещения) не стыкуются', () => {
    const lines = [path('E-1', [0, 0, 2700], [10000, 0, 2700])];
    const items = [5, 6, 7].map((n) => ({
      floorKey: `u${n}`,
      floor: String(n),
      layer: { calc_id: 'c1', polylines: lines },
    }));
    expect(summary(items)).toBeNull();
  });

  it('допуск: 50 мм всегда, лоток до 450 мм по высоте - только через плиту', () => {
    expect(joins(pair(3000, 0, 50))).toBe(true);
    expect(joins(pair(3000, 0, 60))).toBe(false);
    expect(joins(pair(2600))).toBe(true);
    expect(joins(pair(2500))).toBe(false);
    // Разрыв 400 мм в воздухе этажа, не в плите.
    expect(joins(pair(3400, 800))).toBe(false);
  });

  it('концы сравниваются в системе здания: поворот и смещение этажа', () => {
    const [low, high] = pair(3000);
    if (!low || !high?.storey) throw new Error('нет этажа');
    const moved = (offsetMm: [number, number]) => [
      low,
      {
        ...high,
        layer: {
          calc_id: 'c1',
          polylines: [{ ...path('A', [500, 0, 0], [500, 0, 2000]), kind: 'tray' as const }],
        },
        storey: { ...high.storey!, placement: { offsetMm, rotationDeg: 90 } },
      },
    ];
    expect(joins(moved([0, -500]))).toBe(true);
    expect(joins(moved([0, 0]))).toBe(false);
  });

  it('корень без хвостов; повтор листа `@k` - та же линия только при стыке', () => {
    expect(['E-1@2~1', 'E-1^в', 'E-1~б@3'].map(lineRootOf)).toEqual(['E-1', 'E-1', 'E-1']);
    const apart = [storey(1, [cable('E-1', 4), path('E-1@2', [0, 9000, 0], [3000, 9000, 0])])];
    expect(summary(apart)).toBeNull();
    const touching = [storey(1, [cable('E-1', 4), path('E-1@2', [4000, 0, 0], [6000, 0, 0])])];
    expect(summary(touching)).toMatchObject({ totalM: 6 });
  });

  it('длина на этаже и путь из примечания другого куска; чужой расчёт не в счёте', () => {
    const items = [
      storey(1, [cable('К4.РП1-2', 4), cable('К4.РП1-2~т', 1, { kind: 'pipe' }), cable('Б', 50)]),
      storey(1, [cable('К4.РП1-2~2', 3, { note: NOTE })], {
        layer: { calc_id: 'c2', polylines: [cable('К4.РП1-2', 100)] },
      }),
    ];
    expect(summary(items)).toMatchObject({ totalM: 5, floorM: 5, route: null });
    const noted = [storey(1, [cable('К4.РП1-2', 4), cable('К4.РП1-2~2', 3, { note: NOTE })])];
    expect(summary(noted)?.route?.to).toBe('Освещение МОП');
  });

  it('типовой лист: кусок считается только на своих этажах', () => {
    const lines = [cable('A', 2), cable('A~2', 3, { floors: ['3'] })];
    const items = [storey(2, lines), storey(3, lines)];
    expect(summary(items)).toBeNull();
    expect(summary(items, 1)).toMatchObject({ totalM: 5 });
  });

  it('один кусок: пометка о неполноте и путь не теряются', () => {
    expect(summary([storey(1, [cable('A', 2)])])).toBeNull();
    expect(summary([storey(1, [cable('A', 2)], { partial: 'loading' })])).toMatchObject({
      single: true,
      partial: 'loading',
    });
    const noted = summary([storey(1, [cable('К4.РП1-2', 2, { note: NOTE })])]);
    expect(noted).toMatchObject({ single: true, route: { to: 'Освещение МОП' } });
  });

  it('неполнота - по всем видам расчёта, загрузка важнее', () => {
    expect(partialOf(['a', 'b'], new Set(['a', 'b']), false)).toBeUndefined();
    expect(partialOf(['a', 'b'], new Set(['a']), false)).toBe('hidden');
    expect(partialOf(['a', 'b'], new Set(['a']), true)).toBe('loading');
  });
});
