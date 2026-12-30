import type { CadBuildingMasksRead } from '@quantor/api-client';
import { client } from '@quantor/api-client/client';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { storeyQuantities, volumeQuantities } from './floor-quantities';
import {
  needsSheetBuilding,
  readSheetVolume,
  sharedRelease,
  sheetSources,
  toSheetVolume,
  type ISheetBuildingWire,
} from './sheet-building';

const square: [number, number][] = [
  [0, 0],
  [10, 0],
  [10, 10],
  [0, 10],
  [0, 0],
];

/** Посадка вида на оси: страница её не читает. */
const SEAT = { common_axes: [2, 2] as [number, number], residual_mm: 0 };

const wire = (patch: Partial<ISheetBuildingWire> = {}): ISheetBuildingWire => ({
  revision_id: 'r1',
  job_id: 'j1',
  note: 'Черновик',
  grid_release_id: 'g1',
  views_total: 3,
  views_seated: 2,
  views: [
    { view: '4.1', title: 'Плита 2-го этажа', frame: 'building', frame_note: null, ...SEAT },
    {
      view: '5',
      title: null,
      frame: 'volume',
      frame_note: 'Марки только по одной стороне',
      ...SEAT,
    },
    { view: '12', title: null, frame: 'building', frame_note: null, ...SEAT },
  ],
  floors: [
    {
      view: '4.1',
      frame: 'building',
      floor: 2,
      top_mm: 3000,
      slabs: [
        {
          shape: 's',
          kind: 'slab',
          top_mm: 3000,
          thickness_mm: 200,
          area_m2: 100,
          volume_m3: 20,
          holes: 0,
        },
      ],
      verticals: 'v',
      vertical_gaps: [
        { reason: 'Части разной высоты', count: 2, volume_gap_m3: 1.5 },
        { reason: 'Высота не подтверждена', count: 1, volume_gap_m3: null },
      ],
    },
    {
      view: '5',
      frame: 'volume',
      floor: null,
      top_mm: 0,
      slabs: [],
      verticals: 'v',
      vertical_gaps: [],
    },
  ],
  shapes_m: { s: [[square]] },
  verticals_m: { v: [{ id: 'a', kind: 'wall', height_mm: 2800, polygons_m: [[square]] }] },
  excluded: {
    '12': ['На проверке у человека: 2 шт.'],
    '4.1': ['Стена без высоты: 1 шт.'],
    '4.2': ['Край плиты не подтверждён, в модель не вошла: 1 шт., 120.0 м²'],
  },
  slabs_m3: 20,
  verticals_m3: 5,
  volume_gap_m3: 1.5,
  omitted_zones: { count: 3, volume_m3: -2.5, without_volume: 1 },
  omitted_beams: { count: 5, volume_m3: 0, without_volume: 5 },
  omitted_capitals: { count: 0, volume_m3: 0, without_volume: 0 },
  ...patch,
});

const masks = (patch: Partial<CadBuildingMasksRead> = {}): CadBuildingMasksRead => ({
  project_id: 'p1',
  sources: [{ filename: 'А.pdf', revision_id: 'r1', sha256: 'a', job_id: 'j1', sheets: [] }],
  preview: null,
  ...patch,
});

describe('черновик тома по листам: разбор ответа', () => {
  it('этаж получает лист, заголовок, систему координат, тела и недостающий объём', () => {
    const [storey] = toSheetVolume(wire()).storeys;
    expect(storey).toMatchObject({
      view: '4.1',
      page: 4,
      title: 'Плита 2-го этажа',
      frame: 'building',
      floor: 2,
      topMm: 3000,
      gaps: [
        { count: 2, volumeM3: 1.5, reason: 'Части разной высоты' },
        { count: 1, volumeM3: null, reason: 'Высота не подтверждена' },
      ],
    });
    expect(storey?.slabs[0]).toMatchObject({ kind: 'slab', thicknessMm: 200, volumeM3: 20 });
    expect(storey?.verticals[0]?.heightMm).toBe(2800);
    expect(storey?.beams).toEqual([]);
    expect(volumeQuantities(toSheetVolume(wire()))[0]?.rows.map((row) => row.key)).toEqual([
      'slabs',
      'verticals',
    ]);
  });

  it('объём этажа по частям, итог тома отдельно от пропусков и без выдуманной приёмки', () => {
    const beam = {
      id: 'b',
      polygons_m: [[square], [square]],
      top_mm: 2800,
      bottom_mm: 2400,
      width_mm: 400,
      height_mm: 600,
      volume_m3: 1.25,
      source: 'section',
    };
    const volume = toSheetVolume(
      wire({
        floors: [
          {
            ...wire().floors[0]!,
            beams: [beam, { ...beam, top_mm: 2400, bottom_mm: 2200, volume_m3: 0.75 }],
          },
        ],
        beams_m3: 2,
        omitted_beams: { count: 3, volume_m3: 4, without_volume: 1 },
      }),
    );
    const floor = volume.storeys[0]!;
    expect(floor.beams[0]).toMatchObject({
      id: 'b',
      parts: [[square.slice(0, 4)], [square.slice(0, 4)]],
      topMm: 2800,
      bottomMm: 2400,
      heightMm: 600,
      widthMm: 400,
      source: 'section',
    });
    expect(storeyQuantities(floor).at(-1)).toMatchObject({ label: 'Балки', value: 2 });
    expect(volumeQuantities(volume)[0]?.rows.at(-1)).toMatchObject({ key: 'beams', value: 2 });
    expect(volume.omitted[1]).toMatchObject({ kind: 'beams', count: 3, volumeM3: 4 });
    const part = { slabsM3: 0, verticalsM3: 0 };
    const split = { accepted: part, review: part };
    expect(volumeQuantities({ ...volume, split })).toMatchObject([
      { state: null, rows: [{ key: 'beams', value: 2 }] },
    ]);
    const review = { ...part, beamsM3: 2 };
    const accepted = { ...part, beamsM3: null };
    expect(volumeQuantities({ ...volume, split: { accepted, review } })).toMatchObject([
      { state: 'review', rows: [{ key: 'beams', value: 2 }] },
    ]);
  });

  it('вид в осях своего тома остаётся таким и несёт причину', () => {
    expect(toSheetVolume(wire()).storeys[1]).toMatchObject({
      frame: 'volume',
      frameNote: 'Марки только по одной стороне',
    });
  });

  it('у ненарисованного число без объёма отделено от посчитанного', () => {
    expect(toSheetVolume(wire()).omitted).toEqual([
      { kind: 'zones', count: 3, volumeM3: -2.5, withoutVolume: 1 },
      { kind: 'beams', count: 5, volumeM3: 0, withoutVolume: 5 },
      { kind: 'capitals', count: 0, volumeM3: 0, withoutVolume: 0 },
    ]);
  });

  it('отказы идут по порядку листов; частично построен только вид, у которого есть тела', () => {
    const list = toSheetVolume(wire()).notBuilt;
    expect(list.map(({ key, page, partial }) => [key, page, partial])).toEqual([
      ['4.1', 4, true],
      ['4.2', 4, false],
      ['12', 12, false],
    ]);
    expect(list[1]?.reasons).toEqual([
      'Край плиты не подтверждён, в модель не вошла: 1 шт., 120.0 м²',
    ]);
  });

  it('повторные и замыкающая точки кольца убраны, вырожденное кольцо отброшено', () => {
    const doubled = square.flatMap((point): [number, number][] => [point, point]);
    const volume = toSheetVolume(
      wire({
        shapes_m: {
          s: [
            [
              doubled,
              [
                [1, 1],
                [1, 1],
              ],
            ],
            [
              [
                [5, 5],
                [6, 6],
              ],
            ],
          ],
        },
      }),
    );
    expect(volume.storeys[0]?.slabs[0]?.parts).toEqual([[square.slice(0, 4)]]);
  });
});

it('общая сцена стоит на выпуске сетки большинства томов', () => {
  const volume = (grid: string | null) => toSheetVolume(wire({ grid_release_id: grid }));
  expect(sharedRelease([])).toBeNull();
  expect(sharedRelease([volume(null)])).toBeNull();
  expect(sharedRelease([volume('старый'), volume('новый'), volume('новый'), volume(null)])).toBe(
    'новый',
  );
});

describe('черновик тома по листам: запрос', () => {
  afterEach(() => vi.restoreAllMocks());

  const read = () =>
    readSheetVolume('p1', { revisionId: 'r1', jobId: 'j1' }, new AbortController().signal);

  it('просит один том по ревизии', async () => {
    const get = vi.spyOn(client, 'get').mockResolvedValue({ data: wire() } as never);
    await expect(read()).resolves.toMatchObject({ revisionId: 'r1', slabsM3: 20 });
    expect(get.mock.calls[0]?.[0]).toMatchObject({
      url: '/api/v1/projects/{project_id}/cad/building3d/masks/sheets',
      path: { project_id: 'p1' },
      query: { revision_id: 'r1' },
    });
  });

  it('ответ по другой публикации масок не показывает', async () => {
    vi.spyOn(client, 'get').mockResolvedValue({ data: wire({ job_id: 'j2' }) } as never);
    await expect(read()).rejects.toThrow('Контуры тома изменились');
  });
});

describe('когда нужен черновик по листам', () => {
  it('только если масок есть, а прежней сборки нет', () => {
    expect(needsSheetBuilding(masks())).toBe(true);
    expect(needsSheetBuilding(masks({ sources: [] }))).toBe(false);
    expect(needsSheetBuilding(masks({ preview: {} as never }))).toBe(false);
    expect(needsSheetBuilding(masks({ site: {} as never }))).toBe(false);
    expect(needsSheetBuilding(masks({ drafts: [{} as never] }))).toBe(false);
    expect(needsSheetBuilding(masks({ assemblies: [{} as never] }))).toBe(false);
  });

  it('имена томов - без общего начала, порядок - числовой', () => {
    const source = (filename: string) => ({ filename, revision_id: filename, job_id: 'j' });
    const files = ['00-КР2.ГЧ.К10.pdf', '00-КР2.ГЧ.К2.pdf', '00-КР2.ГЧ.СТ.PDF'];
    expect(sheetSources(files.map(source)).map((item) => item.name)).toEqual(['К2', 'К10', 'СТ']);
    expect(sheetSources([source('00-КР2.pdf')])[0]?.name).toBe('00-КР2');
  });
});
