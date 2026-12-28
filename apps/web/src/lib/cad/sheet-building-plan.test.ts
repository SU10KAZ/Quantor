import { describe, expect, it } from 'vitest';

import type { ISheetStorey } from './sheet-building';
import { createSheetPlanner, storeyRange, type ISheetFilter } from './sheet-building-plan';

const ring = (x: number, y: number, size: number) =>
  [
    [x, y],
    [x + size, y],
    [x + size, y + size],
    [x, y + size],
  ] as const;

const storey = (key: string, patch: Partial<ISheetStorey> = {}): ISheetStorey => ({
  key,
  revisionId: 'a',
  view: '1',
  page: 1,
  title: null,
  frame: 'building',
  frameNote: null,
  floor: 1,
  topMm: 0,
  slabs: [
    {
      kind: 'slab',
      parts: [[ring(0, 0, 10)]],
      topMm: 0,
      thicknessMm: 200,
      areaM2: 100,
      volumeM3: 20,
      repeatedM2: null,
    },
  ],
  verticals: [{ parts: [[ring(1, 1, 1)]], heightMm: 3000 }],
  gaps: [],
  ...patch,
});

const all: ISheetFilter = {
  volumes: new Set(['a', 'b']),
  kinds: new Set(['slab', 'foundation', 'vertical']),
  cutMm: null,
};
const nameOf = (id: string) => `Том ${id}`;

describe('план сцены черновика', () => {
  const low = storey('low');
  const high = storey('high', {
    floor: 2,
    topMm: 3000,
    slabs: [{ ...low.slabs[0]!, topMm: 3000 }],
  });
  const far = storey('far', {
    revisionId: 'b',
    slabs: [{ ...low.slabs[0]!, parts: [[ring(90, 0, 10)]] }],
    verticals: [],
  });

  it('тела стоят в метрах от общего нуля: пришедший том не сдвигает построенные', () => {
    const planner = createSheetPlanner();
    const one = planner([low], all, nameOf);
    const two = planner([low, far], all, nameOf);
    expect(one?.floors[0]?.levels?.[0]).toMatchObject({ top: 0, depth: 0.2 });
    expect(one?.floors[0]?.maskVerticals?.[0]).toMatchObject({ top: 3, depth: 3 });
    expect(two?.floors[0]).toBe(one?.floors[0]);
    expect(one?.center).toEqual([5, 5]);
    expect(two?.center).toEqual([50, 5]);
    expect(two?.labels.map((label) => label.text)).toEqual(['Том a', 'Том b']);
  });

  it('выключенный том, чужой этаж и вид конструкций скрываются без пересборки', () => {
    const planner = createSheetPlanner();
    const storeys = [low, high, far];
    const full = planner(storeys, all, nameOf);
    const check = (filter: Partial<ISheetFilter>) => {
      const plan = planner(storeys, { ...all, ...filter }, nameOf);
      expect(plan?.floors).toEqual(full?.floors);
      plan?.floors.forEach((spec, index) => expect(spec).toBe(full?.floors[index]));
      return Object.fromEntries(plan?.hidden ?? []);
    };
    expect(check({})).toEqual({});
    expect(check({ volumes: new Set(['a']) })).toEqual({ far: 'all' });
    expect(check({ floor: 2 })).toEqual({ low: 'all', far: 'all' });
    expect(check({ kinds: new Set(['vertical']) })).toEqual({
      low: 'slabs',
      high: 'slabs',
      far: 'all',
    });
    expect(check({ kinds: new Set(['slab']) })).toEqual({ low: 'verticals', high: 'verticals' });
  });

  it('срез обрезает стены этажа, выше среза - скрыто, ниже - тот же объект', () => {
    const planner = createSheetPlanner();
    const storeys = [low, high];
    const full = planner(storeys, all, nameOf);
    const cut = planner(storeys, { ...all, cutMm: 1500 }, nameOf);
    expect(cut?.floors[0]?.maskVerticals?.[0]).toMatchObject({ top: 1.5, depth: 1.5 });
    expect(cut?.floors[0]?.levels?.[0]).toMatchObject({ top: 0, depth: 0.2 });
    expect(cut?.hidden?.get('high')).toBe('all');
    const upper = planner(storeys, { ...all, cutMm: 4000 }, nameOf);
    expect(upper?.floors[0]).toStrictEqual(full?.floors[0]);
    expect(upper?.floors[1]?.maskVerticals?.[0]).toMatchObject({ top: 4, depth: 1 });
  });

  it('фундамент и плита одного этажа выключаются по отдельности', () => {
    const mixed = storey('mixed', {
      slabs: [
        low.slabs[0]!,
        { ...low.slabs[0]!, kind: 'foundation', topMm: -200, thicknessMm: 800 },
      ],
      verticals: [],
    });
    const planner = createSheetPlanner();
    expect(planner([mixed], all, nameOf)?.floors[0]?.levels).toHaveLength(2);
    const only = planner([mixed], { ...all, kinds: new Set(['foundation']) }, nameOf);
    expect(only?.floors[0]?.levels).toEqual([expect.objectContaining({ top: -0.2, depth: 0.8 })]);
    expect(storeyRange(mixed)).toEqual([-1000, 0]);
  });

  it('скрыто всё - план остаётся, подписей нет; этажей нет - плана нет', () => {
    const planner = createSheetPlanner();
    const none = planner([low], { ...all, volumes: new Set() }, nameOf);
    expect(none?.labels).toEqual([]);
    expect(none?.hidden?.get('low')).toBe('all');
    expect(planner([], all, nameOf)).toBeNull();
  });
});
