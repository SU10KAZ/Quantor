import { describe, expect, it } from 'vitest';

import type { ISheetStorey, ISheetVolume, SheetFrame } from './sheet-building';
import { layoutSheetBuilding } from './sheet-building-layout';

const square = (x: number, y: number, size = 10) =>
  [
    [x, y],
    [x + size, y],
    [x + size, y + size],
    [x, y + size],
  ] as const;

const floor = (revisionId: string, frame: SheetFrame, page = 1, x = 0, y = 0): ISheetStorey => ({
  key: `${revisionId}:${page}`,
  revisionId,
  frame,
  frameNote: null,
  page,
  view: String(page),
  title: null,
  floor: page,
  topMm: page * 3000,
  slabs: [
    {
      kind: 'slab',
      parts: [[square(x, y), square(x + 1, y + 2, 1)]],
      topMm: page * 3000,
      thicknessMm: 200,
      areaM2: 99,
      volumeM3: 19.8,
      repeatedM2: null,
    },
  ],
  verticals: [],
  beams: [],
  gaps: [],
});

const volume = (gridReleaseId: string | null, ...storeys: ISheetStorey[]): ISheetVolume => ({
  revisionId: storeys[0]!.revisionId,
  gridReleaseId,
  storeys,
  note: '',
  viewsTotal: storeys.length,
  viewsSeated: storeys.length,
  slabsM3: 0,
  verticalsM3: 0,
  gapM3: 0,
  split: null,
  notBuilt: [],
  omitted: [],
});

const origin = (storey: ISheetStorey) => storey.slabs[0]!.parts[0]![0]![0]!;

/** Габариты всех тел группы должны отделяться хотя бы по одной из осей. */
const expectSeparated = (...groups: ISheetStorey[][]) => {
  const boxes = groups.map((group) => {
    const points = group.flatMap((item) =>
      [...item.slabs, ...item.verticals, ...item.beams].flatMap(({ parts }) => parts.flat(2)),
    );
    const xs = points.map(([x]) => x);
    const ys = points.map(([, y]) => y);
    return { x0: Math.min(...xs), y0: Math.min(...ys), x1: Math.max(...xs), y1: Math.max(...ys) };
  });
  boxes.forEach((a, index) => {
    for (const b of boxes.slice(index + 1))
      expect(Math.max(a.x0 - b.x1, b.x0 - a.x1, a.y0 - b.y1, b.y0 - a.y1)).toBeGreaterThan(0);
  });
};

describe('общая сцена томов КР', () => {
  it('сохраняет общую сетку и порядок этажей, разносит локальные оси по ревизиям', () => {
    const a = floor('a', 'building');
    const b = floor('b', 'building', 1, 40, 30);
    const local = floor('a', 'volume', 2);
    const upper = floor('a', 'volume', 3, -5, 7);
    const volumes = [volume('g', a, local, upper), volume('g', b, floor('b', 'volume', 2))];
    const { storeys, detached } = layoutSheetBuilding(volumes, 'g');
    expect(storeys.map((s) => s.key)).toEqual(['a:1', 'a:2', 'a:3', 'b:1', 'b:2']);
    expect(storeys[0]).toBe(a);
    expect(storeys[3]).toBe(b);
    expect(Object.fromEntries(detached)).toEqual({
      'a:2': 'Отдельно · оси тома',
      'a:3': 'Отдельно · оси тома',
      'b:2': 'Отдельно · оси тома',
    });
    const [x, y] = origin(storeys[1]!);
    expect(origin(storeys[2]!)).toEqual([x - 5, y + 7]);
    expectSeparated([a, b], [storeys[1]!, storeys[2]!], [storeys[4]!]);
  });

  it('двигает чужой выпуск целиком, даже если его id совпадает с именем локальной группы', () => {
    const { storeys, detached } = layoutSheetBuilding(
      [
        volume('g', floor('a', 'building'), floor('a', 'volume', 2)),
        volume('a', floor('b', 'building')),
        volume('h', floor('c', 'building')),
        volume('a', floor('d', 'building', 1, 30, -20)),
      ],
      'g',
    );
    const [x, y] = origin(storeys[2]!);
    expect(origin(storeys[4]!)).toEqual([x + 30, y - 20]);
    expectSeparated([storeys[0]!], [storeys[1]!], [storeys[2]!, storeys[4]!], [storeys[3]!]);
    for (const item of storeys.slice(2))
      expect(detached.get(item.key)).toBe('Отдельно · другая сетка');
  });

  it.each([null, '', ' '])('без выпуска (%s) разносит ревизии и системы у начала сцены', (id) => {
    const { storeys, detached } = layoutSheetBuilding(
      [
        volume(id, floor('a', 'building', 1, 1e6, -1e6), floor('a', 'volume', 2, 1e6, -1e6)),
        volume(id, floor('b', 'building', 1, -1e6, 1e6)),
      ],
      id,
    );
    expectSeparated(...storeys.map((item) => [item]));
    expect(detached.size).toBe(3);
    expect(detached.get('a:1')).toBe('Отдельно · другая сетка');
    expect(detached.get('a:2')).toBe('Отдельно · оси тома');
    for (const item of storeys)
      for (const value of origin(item)) expect(Math.abs(value)).toBeLessThan(100);
  });

  it('одинаково переносит все кольца и части, сохраняет отметки и дополнительные поля', () => {
    const base = floor('a', 'volume', 2);
    const beam = {
      id: 'b1',
      parts: [[square(-50, -50), square(-49, -49, 2)], [square(80, 60)]],
      topMm: 6000,
      bottomMm: 5500,
      widthMm: 300,
      heightMm: 500,
      volumeM3: 1,
      source: 'section',
      mark: 'Б1',
    };
    const local = {
      ...base,
      beams: [beam],
      verticals: [{ heightMm: 3000, parts: [[square(-90, -90)]] }],
      gaps: [{ count: 1, volumeM3: null, reason: 'Нет высоты' }],
      extra: 'поле этажа',
    };
    const volumes = [volume('g', floor('a', 'building'), local)];
    const before = structuredClone(volumes);
    const { storeys } = layoutSheetBuilding(volumes, 'g');
    const moved = storeys[1]!;
    expectSeparated([storeys[0]!], [moved]);
    const [x, y] = origin(moved);
    expect(moved).toEqual({
      ...local,
      slabs: [{ ...base.slabs[0], parts: [[square(x, y), square(x + 1, y + 2, 1)]] }],
      verticals: [{ heightMm: 3000, parts: [[square(x - 90, y - 90)]] }],
      beams: [
        {
          ...beam,
          parts: [[square(x - 50, y - 50), square(x - 49, y - 49, 2)], [square(x + 80, y + 60)]],
        },
      ],
    });
    expect(volumes).toEqual(before);
  });

  it('делит типовую геометрию и возвращает те же этажи только при том же сдвиге', () => {
    const main = volume('g', floor('a', 'building'));
    const typical = floor('b', 'volume');
    const verticals = [{ heightMm: 3000, parts: [[square(2, 2, 1)]] }];
    const floors = Array.from({ length: 100 }, (_, i) => ({
      ...floor('b', 'volume', i + 1),
      slabs: [{ ...typical.slabs[0]!, topMm: (i + 1) * 3000 }],
      verticals,
    }));
    const local = volume(null, ...floors);
    const first = layoutSheetBuilding([main, local], 'g').storeys;
    const again = layoutSheetBuilding([main, { ...local }], 'g').storeys;
    for (const [i, item] of first.entries()) {
      expect(again[i]).toBe(item);
      if (i === 0) continue;
      expect(item.slabs[0]!.parts).toBe(first[1]!.slabs[0]!.parts);
      expect(item.verticals).toBe(first[1]!.verticals);
    }
    const other = volume('g', floor('a', 'building', 1, 100, 200));
    const next = layoutSheetBuilding([other, local], 'g').storeys;
    const [x, y] = origin(first[1]!);
    expect(origin(next[1]!)).toEqual([x + 100, y + 200]);
    expect(next[1]).not.toBe(first[1]);
  });

  it('оставляет одиночный том на месте и обрабатывает этажи без тел', () => {
    expect(layoutSheetBuilding([], null)).toEqual({ storeys: [], detached: new Map() });
    const solo = floor('a', 'volume', 1, -90, 50);
    expect(layoutSheetBuilding([volume(null, solo)], null).storeys[0]).toBe(solo);
    const empty = { ...floor('b', 'building'), slabs: [] };
    const result = layoutSheetBuilding([volume(null, empty), volume(null, solo)], null);
    expect(result.storeys[0]).toBe(empty);
    expect(origin(result.storeys[1]!)).toEqual([0, 0]);
  });
});
