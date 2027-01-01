import { describe, expect, it } from 'vitest';

import { explodeOffsets, viewerBounds } from './building-viewer-geometry';
import type { ISheetBeam, ISheetStorey } from './sheet-building';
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
  beams: [],
  gaps: [],
  ...patch,
});

const all: ISheetFilter = {
  volumes: new Set(['a', 'b']),
  kinds: new Set(['slab', 'foundation', 'vertical', 'beam']),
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
  const beam: ISheetBeam = {
    id: 'b1',
    parts: [[ring(20, 4, 2), ring(20.5, 4.5, 1)], [ring(23, 4, 1)]],
    topMm: 2800,
    bottomMm: 2400,
    widthMm: 300,
    heightMm: 600,
    volumeM3: 1.6,
    source: 'section',
  };
  const withBeams = {
    ...high,
    beams: [beam, { ...beam, parts: [[ring(20, 4, 1)]], topMm: 6400, bottomMm: 6000 }],
  };

  it('свои оси и общая сетка внутри одного тома получают раздельные подписи', () => {
    const local = { ...far, revisionId: 'a', frame: 'volume' as const };
    const detached = new Map([['far', 'Отдельно · оси тома']]);
    const plan = createSheetPlanner()([low, local], { ...all, detached }, nameOf)!;
    expect(plan.labels).toMatchObject([
      { key: 'a', x: 5, text: 'Том a' },
      { key: 'a:volume', x: 95, note: 'Отдельно · оси тома' },
    ]);
  });

  it('балки стоят в осях тома по отметкам каждой части, входят в габариты и разнесение', () => {
    const plan = createSheetPlanner()([low, withBeams], all, nameOf)!;
    const floor = plan.floors[1]!;
    expect(floor.maskBeams).toEqual([
      { id: 'b1', shell: ring(20, 4, 2), holes: [ring(20.5, 4.5, 1)], top: 2.8, depth: 0.4 },
      { id: 'b1', shell: ring(23, 4, 1), holes: [], top: 2.8, depth: 0.4 },
      { id: 'b1', shell: ring(20, 4, 1), holes: [], top: 6.4, depth: 0.4 },
    ]);
    expect(storeyRange(withBeams)).toEqual([2400, 6400]);
    expect(plan.center).toEqual([12, 5]);
    expect(plan.size.height).toBeCloseTo(6.6);
    expect(plan.labels[0]).toMatchObject({ floorKey: 'high', y: 8.4 });
    expect(explodeOffsets(plan).get('high')).toBe(4.5);
    expect(viewerBounds(plan, true).center[1]).toBeCloseTo(5.35);
  });

  it('слой балок изолируется, режется по высоте и выключается без потери остальных тел', () => {
    const planner = createSheetPlanner();
    const storeys = [low, withBeams];
    const only: ISheetFilter = { ...all, floor: 2, kinds: new Set(['beam']), cutMm: 2600 };
    const plan = planner(storeys, only, nameOf)!;
    expect(plan.hidden?.get('low')).toBe('all');
    expect(plan.center).toEqual([22, 5]);
    expect(plan.size.height).toBeCloseTo(0.2);
    expect(plan.floors[1]).toMatchObject({ hideSlab: true, levels: [], maskVerticals: [] });
    expect(plan.floors[1]?.maskBeams).toHaveLength(2);
    expect(plan.floors[1]?.maskBeams?.[0]).toMatchObject({ top: 2.6, depth: 0.2 });
    expect(planner(storeys, { ...only, cutMm: 2400 }, nameOf)?.labels).toEqual([]);
    const off = planner(storeys, { ...all, kinds: new Set(['slab', 'vertical']) }, nameOf)!;
    expect(off.floors[1]?.maskBeams).toEqual([]);
    expect(off.floors[1]?.levels).toHaveLength(1);
    expect(off.floors[1]?.maskVerticals).toHaveLength(1);
    expect(off.center).toEqual([5, 5]);
    expect(planner(storeys, all, nameOf)?.floors[1]?.maskBeams).toHaveLength(3);
  });

  it('этаж только с балками виден и скрывается вместе с томом', () => {
    const item = { ...high, slabs: [], verticals: [], beams: [beam] };
    const planner = createSheetPlanner();
    const plan = planner([item], all, nameOf)!;
    expect(storeyRange(item)).toEqual([2400, 2800]);
    expect(plan.size.height).toBeCloseTo(0.4);
    expect(viewerBounds(plan, false).center[1]).toBeCloseTo(2.6);
    const hidden = planner([item], { ...all, volumes: new Set() }, nameOf);
    expect(hidden?.hidden?.get('high')).toBe('all');
    expect(hidden?.labels).toEqual([]);
    const off = planner([item], { ...all, kinds: new Set(['slab']) }, nameOf);
    expect(off?.hidden?.get('high')).toBe('all');
    expect(off?.labels).toEqual([]);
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
