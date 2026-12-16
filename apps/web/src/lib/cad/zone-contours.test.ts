import { describe, expect, it } from 'vitest';

import { contoursAt, joinContour, validContour, zoneContours, zoneContext } from './zone-contours';
import { buildSnapIndex, snapCandidates, snapPoint, type ISnapShape } from './zone-snap';
import { isWallSnapLayer } from './zone-snap-walls';

const scale = { x: 1000, y: 500 };
const outer: ISnapShape = {
  closed: true,
  points: [
    [0, 0],
    [1, 0],
    [1, 1],
    [0, 1],
  ],
};
const inner: ISnapShape = {
  closed: false,
  points: [
    [0.2, 0.2],
    [0.8, 0.2],
    [0.8, 0.8],
    [0.2, 0.8],
  ],
};

describe('Контуры зон', () => {
  it('учитывает вырезы и поворот: внутри пустоты нет контакта с материалом плиты', () => {
    const masks = {
      revision_id: 'r',
      page_index: 1,
      sheet_kind: 'horizontal',
      mask_status: 'ready',
      page_size_pt: [100, 200],
      rotation: 90,
      window_pt: null,
      elements: [
        {
          id: 'slab',
          element_class: 'slab',
          details: { tops: { '3': 9000 } },
          polygons_pt: [
            [
              [
                [0, 0],
                [200, 0],
                [200, 100],
                [0, 100],
              ],
              [
                [20, 10],
                [60, 10],
                [60, 30],
                [20, 30],
              ],
            ],
          ],
        },
      ],
    };
    const context = zoneContext(
      [
        [0.75, 0.12],
        [0.8, 0.2],
        [0.75, 0.22],
      ],
      masks,
    );
    expect(context).toEqual({ openings: ['slab · кольцо 1.1'], neighbors: [], levels: [] });
    expect(
      zoneContext(
        [
          [0.6, 0.12],
          [0.8, 0.2],
          [0.75, 0.22],
        ],
        masks,
      )?.levels,
    ).toEqual(['этаж 3: 9000 мм']);
  });
  it('добавление части только по общей грани, не через зазор и не внутри', () => {
    const zone: [number, number][] = [
      [0, 0],
      [0.5, 0],
      [0.5, 1],
      [0, 1],
    ];
    expect(
      joinContour(zone, [
        [0.5, 0],
        [1, 0],
        [1, 1],
        [0.5, 1],
      ]),
    ).toHaveLength(6);
    expect(
      joinContour(zone, [
        [0.51, 0],
        [1, 0],
        [1, 1],
        [0.51, 1],
      ]),
    ).toBeNull();
    expect(
      joinContour(zone, [
        [0.5, 0],
        [0.25, 0.5],
        [0.5, 1],
      ]),
    ).toBeNull();
    expect(zone).toHaveLength(4);
  });
  it('вложенные кольца от меньшего к большему, повтор конца не создаёт разрыв', () => {
    const items = zoneContours([outer, { ...inner, points: [...inner.points, [0.2, 0.2]] }], []);
    expect(contoursAt(items, [0.5, 0.5], scale)).toEqual([items[1], items[0]]);
    expect(items[1]).toMatchObject({ closed: true, points: inner.points });
  });

  it('для открытого пути доступны только реальные рёбра, замыкание не меняет исходник', () => {
    const items = zoneContours([inner], []);
    expect(contoursAt(items, [0.2, 0.5], scale)).toEqual([]);
    expect(contoursAt(items, [0.8, 0.5], scale)).toEqual(items);
    expect(validContour(items[0]?.points ?? [])).toBe(true);
    expect(items[0]?.closed).toBe(false);
  });

  it('отклоняет самопересечение замыкающей хорды, возврат, выход с листа', () => {
    expect(
      validContour([
        [0, 0],
        [1, 0],
        [0, 1],
        [1, 0.6],
      ]),
    ).toBe(false);
    expect(
      validContour([
        [0, 0],
        [1, 0],
        [0.5, 0],
        [0, 1],
      ]),
    ).toBe(false);
    expect(
      validContour([
        [0, 0],
        [1.01, 0],
        [0, 1],
      ]),
    ).toBe(false);
  });
});

describe('Привязка на гранях', () => {
  const walls = buildSnapIndex([
    {
      closed: false,
      points: [
        [0, 0],
        [1, 1],
      ],
    },
  ]);
  const index = buildSnapIndex([
    {
      closed: false,
      points: [
        [0.5, 0],
        [0.5, 1],
      ],
    },
  ]);
  const options = { scale, walls, index, placed: [], shift: false, alt: false };
  const raw = { x: 0.504, y: 0.498 };

  it('пересечение наклонной грани и зоны, переключение в обе стороны, Alt', () => {
    const hits = snapCandidates(raw, options);
    expect(hits).toHaveLength(3);
    expect(hits[0]).toEqual({ point: { x: 0.5, y: 0.5 }, kind: 'intersection' });
    expect(snapPoint(raw, { ...options, candidate: 1 })).toEqual(hits[1]);
    expect(snapPoint(raw, { ...options, candidate: -1 })).toEqual(hits[2]);
    expect(snapCandidates(raw, { ...options, alt: true })).toEqual([]);
    expect(snapCandidates({ x: 0.5, y: 0.5 }, options)).toHaveLength(1);
  });

  it('физический предел действует и на зоны при наличии кадра', () => {
    const mm = { x: 100_000, y: 50_000 };
    expect(snapCandidates(raw, { ...options, walls: { ...walls, mm } })).toEqual([]);
    expect(
      snapCandidates(raw, { ...options, walls: { ...walls, mm }, radiusMm: 500 }),
    ).toHaveLength(3);
  });

  it('только конструктивные слои', () => {
    expect(isWallSnapLayer('01_КЛАДКА')).toBe(true);
    for (const layer of ['02_МОНОЛИТ_ШТРИХОВКА', '01_КЛАДКА_РАЗМЕРЫ', '02_МОНОЛИТ_ТЕКСТ']) {
      expect(isWallSnapLayer(layer)).toBe(false);
    }
  });
});
