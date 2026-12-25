import type {
  CadMaskSiteRead,
  CadMonolithSheetMasksRead,
  CadSiteLevelRead,
} from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import { maskReviewGroups } from './mask-review-groups';
import { sourceContour } from './mask-review';
import { buildSnapIndex, snapPoint } from './zone-snap';
import { siteReviewGroups } from './site-review-groups';

const mask = (id: string, x: number, mm = 200) => ({
  id,
  element_class: 'review',
  details: { view: '1.1', reason: 'small_component', mm },
  polygons_pt: [
    [
      [
        [x, 1],
        [x + 2, 1],
        [x, 3],
      ],
    ],
  ],
});
const sheet: CadMonolithSheetMasksRead = {
  page_index: 1,
  revision_id: 'r',
  page_size_pt: [100, 100],
  rotation: 0,
  mask_status: 'pending',
  sheet_kind: 'plan',
  window_pt: null,
  axes: { x_pt: { A: 0, B: 10, C: 20 }, y_pt: { '1': 0, '2': 10 } },
  elements: [mask('a', 1, 150), mask('b', 4), mask('c', 7), mask('d', 12)],
};

describe('Узлы листа', () => {
  const vertical = {
    ...mask('outside', 20),
    polygons_pt: [
      [
        [
          [20, 60],
          [40, 60],
          [40, 80],
          [20, 80],
          [20, 60],
        ],
      ],
    ],
    details: { view: '1.1', roi: 1, reason: 'outside_grid', origin: 'vertical' },
  };
  const multi: CadMonolithSheetMasksRead = {
    ...sheet,
    rotation: 90,
    page_size_pt: [100, 200],
    elements: [vertical],
    plan_regions_norm: [
      [0, 0, 0.6, 1],
      [0.6, 0, 1, 1],
    ],
    region_grids: [
      { roi: 1, building: '1', axes: { x_pt: { '1/1': 70 } }, warnings: [] },
      { roi: 1, building: '2', axes: { x_pt: { '2/2': 60 } }, warnings: [] },
      { roi: 2, building: '1', axes: { x_pt: { '1/1': 70 } }, warnings: [] },
    ],
    axis_spans: [
      { roi: 1, label: 'А', start: [0.5, 0.15], end: [0, 0.15], paired: true },
      { roi: 1, label: '1/1', start: [0.3, 0.4], end: [0.3, 0.05], paired: false },
      { roi: 1, label: '2/2', start: [0.4, 0.05], end: [0.4, 0.9], paired: true },
      { roi: 1, label: 'Б', start: [0, 0.16], end: [0.28, 0.16], paired: false },
      { roi: 2, label: 'В', start: [0, 0.12], end: [1, 0.12], paired: true },
    ],
  };
  it('показывает только сквозные оси из PDF своего вида и отличает одну марку', () => {
    const groups = maskReviewGroups(multi);
    expect(groups[0]?.sample.item.place).toBe('Оси через контур: А, 1/1 (одна марка)');
    expect(groups[0]?.sample.item.el).toBe(vertical);
    expect(groups[0]?.sample.cause).toBe('Возможная вертикаль за сеткой осей');
    expect(maskReviewGroups({ ...multi, axis_spans: [] })[0]?.sample.item.place).toBeUndefined();
    for (const view of ['2.1', '1.2', '1.x']) {
      const el = { ...vertical, details: { ...vertical.details, view } };
      expect(maskReviewGroups({ ...multi, elements: [el] })[0]?.sample.item.place).toBeUndefined();
    }
  });
  it('не проводит оси в промежутке между частями и сохраняет отдельные проверки', () => {
    const separated = {
      ...vertical,
      polygons_pt: [
        [
          [
            [20, 60],
            [25, 60],
            [25, 65],
            [20, 65],
          ],
        ],
        [
          [
            [35, 75],
            [40, 75],
            [40, 80],
            [35, 80],
          ],
        ],
      ],
    };
    const groups = maskReviewGroups({
      ...multi,
      elements: [separated, { ...vertical, id: 'b' }, { ...vertical, id: 'c' }],
    });
    expect(groups).toHaveLength(3);
    expect(groups[0]?.sample.item.place).toBeUndefined();
    expect(groups[1]?.sample.item.place).toBe(groups[2]?.sample.item.place);
    const partial = maskReviewGroups({
      ...multi,
      elements: [separated],
      axis_spans: [{ roi: 1, label: 'Б', start: [0, 0.18], end: [0.28, 0.18], paired: false }],
    });
    expect(partial[0]?.sample.item.place).toBe('Ось через контур: Б (одна марка)');
  });
  it('не переносит ориентир на плиту или за границу вида', () => {
    const elements = [
      { ...vertical, details: { ...vertical.details, origin: 'slab' } },
      {
        ...vertical,
        id: 'outside-roi',
        polygons_pt: [
          [
            [
              [10, 30],
              [40, 30],
              [40, 80],
            ],
          ],
        ],
      },
    ];
    expect(maskReviewGroups({ ...multi, elements }).map((g) => g.sample.item.place)).toEqual([
      undefined,
      undefined,
    ]);
  });
  it('различает причины проверки одинаковых маршей, в том числе зоны старой публикации', () => {
    const groups = maskReviewGroups({
      ...sheet,
      elements: ['count', 'arrows', undefined].map((stair_hold, i) => ({
        ...mask(String(i), 1),
        element_class: 'shaft_review',
        details: { view: '1.1', opening_review: 'stairs', stair_hold },
      })),
    });
    expect(groups.map((g) => g.sample.cause)).toEqual([
      'Лестница без 3D · Сверьте число ступеней в обоих маршах',
      'Лестница без 3D · Проверьте направления стрелок подъёма',
      'Проверить вырез у лестницы',
    ]);
  });
  it('привязка по исходным рёбрам повёрнутого листа сохраняет ID и отклоняет неоднозначность', () => {
    const proof = {
      schema: 'cad_monolith.primitive_review.v1',
      edge_match: true,
      ambiguous: 0,
      edge_count: 4,
      source_ring_pt: [
        [20, 10],
        [50, 10],
        [50, 30],
        [20, 30],
      ],
      edges: [0, 1, 2, 3].map((side) => ({ side, primitive: `1:10:0:${side}` })),
    };
    const masks = {
      ...sheet,
      rotation: 90,
      page_size_pt: [100, 200],
      elements: [{ ...mask('hole', 1), details: { primitive_review: proof } }],
    };
    const contour = sourceContour(masks, 'hole');
    expect(contour?.snap.points[0]).toEqual([0.9, 0.1]);
    if (!contour) throw new Error('Нет привязки');
    const result = snapPoint(
      { x: 0.901, y: 0.17 },
      {
        index: buildSnapIndex([]),
        walls: { ...buildSnapIndex([]), sourceIndex: buildSnapIndex([contour.snap]) },
        scale: { x: 1000, y: 2000 },
        alt: false,
        shift: false,
        placed: [],
      },
    );
    expect(result.kind).toBe('edge');
    expect(result.point.x).toBe(0.9);
    expect(result.label).toContain('1:10:0:0');
    // Сетка вида взята со схемы-ключа: размер считается по подтверждённому масштабу листа.
    const key = {
      ...masks,
      scale_confirmed: true,
      mm_per_pt: 10,
      axes: { x_pt: { '5/1': 10 }, y_pt: { '5/А': 10 } },
      elements: masks.elements.map((el) => ({ ...el, details: { ...el.details, roi: 1 } })),
      region_grids: [
        { roi: 1, building: null, axes: { x_pt: { '3': 10 } }, warnings: [], mm_per_pt: 50 },
      ],
    };
    expect(sourceContour(key, 'hole')?.snap.mm).toEqual({ x: 1000, y: 2000 });
    const own = [{ ...key.region_grids[0]!, axes: { x_pt: { '5/1': 10 } } }];
    expect(sourceContour({ ...key, region_grids: own }, 'hole')?.snap.mm?.x).toBe(5000);
    expect(sourceContour({ ...masks, page_index: 2 }, 'hole')).toBeNull();
    const [original] = masks.elements;
    if (!original) throw new Error('Нет исходной маски');
    const ring = proof.source_ring_pt;
    const cut = [
      [24, 16],
      [26, 16],
      [26, 18],
      [24, 18],
    ];
    for (const polygons_pt of [[[ring, cut]], [[ring], [cut]]]) {
      expect(
        sourceContour({ ...masks, elements: [{ ...original, polygons_pt }] }, 'hole'),
      ).toBeNull();
    }
    expect(sourceContour({ ...masks, elements: [original, original] }, 'hole')).toBeNull();
    proof.ambiguous = 1;
    expect(sourceContour(masks, 'hole')).toBeNull();
  });
  it('поднимает подписанную рамку выше неподтверждённого выреза, но ниже конфликта сетки', () => {
    const groups = maskReviewGroups({
      ...sheet,
      elements: [
        { ...mask('ring', 1), details: { reason: 'small_ring' } },
        {
          ...mask('frame', 3),
          details: { reason: 'missing_opening', primitive_suggestion: 'possible_opening' },
        },
        { ...mask('grid', 5), details: { reason: 'outside_grid' } },
      ],
    });
    expect(groups.map((g) => g.sample.item.el.id)).toEqual(['grid', 'frame', 'ring']);
  });
  it('выбирает наиболее частый вариант, сохраняет исключения и не смешивает пролёты', () => {
    const groups = maskReviewGroups(sheet);
    expect(groups).toHaveLength(2);
    expect(groups[0]?.sample.item.el.id).toBe('b');
    expect(groups[0]?.typical.map((m) => m.item.el.id)).toEqual(['b', 'c']);
    expect(groups[0]?.exceptions.map((m) => m.item.el.id)).toEqual(['a']);
    expect(groups[1]?.sample.item.place).toBe('B–C / 1–2');
  });
  it('не объединяет без осей или с разным источником, учитывает поворот сетки', () => {
    expect(maskReviewGroups({ ...sheet, axes: null })).toHaveLength(4);
    const first = mask('e', 2);
    const other = { ...first, id: 'f', details: { ...first.details, source: 'linework' } };
    const groups = maskReviewGroups({
      ...sheet,
      axes: { ...sheet.axes, rotation_deg: 90 },
      elements: [first, other],
    });
    expect(groups).toHaveLength(2);
    expect(groups[0]?.sample.item.place).toBe('A–B / 1–2');
  });
  it('называет причину движка словами, а не кодом', () => {
    const causes = ['view_skipped', 'upright_unmarked', 'no_region', 'no_height'].map((reason) => {
      const [group] = maskReviewGroups({
        ...sheet,
        elements: [{ ...mask('e', 1), details: { reason } }],
      });
      return group?.sample.cause;
    });
    expect(causes).toEqual([
      'Вид не построен · причина в замечаниях листа',
      'Закраска без марки вертикали · стена или парапет',
      'Участок другой толщины без границы',
      'Балка: высота не прочитана',
    ]);
  });
  it('сначала показывает сетку, затем проёмы, фрагменты и выборочную сверку', () => {
    const base = mask('e', 1);
    const groups = maskReviewGroups({
      ...sheet,
      elements: [
        { ...base, id: 'p', element_class: 'slab', details: {} },
        base,
        { ...base, id: 'hole', element_class: 'shaft_review', details: {} },
        { ...base, id: 'grid', details: { reason: 'outside_grid' } },
      ],
    });
    expect(groups.map((g) => g.sample.item.el.id)).toEqual(['grid', 'hole', 'e', 'p']);
  });
});

const level = (n: number): CadSiteLevelRead => ({
  label: `Этаж ${n}`,
  top_mm: n * 3000,
  zone: 'tower',
  slab_view: `${n}.1`,
  vertical_view: null,
  vertical_top_mm: null,
  thickness_mm: null,
  grid: 'A',
  note: '',
});
const site: CadMaskSiteRead = {
  accepted: false,
  job_id: 'job',
  revision_id: 'r',
  reference: '1.1',
  masks_sha256: 'hash',
  levels: [level(1), level(2), { ...level(3), grid: 'B' }, level(4), { ...level(5), grid: null }],
  views: Object.fromEntries(
    [1, 2, 3, 5].map((n) => [
      `${n}.1`,
      {
        residual_mm: 0,
        verticals_m: [],
        slabs_m: [
          [
            [
              [0, 0],
              [0, 2],
              [2, 2],
            ],
          ],
        ],
      },
    ]),
  ),
};

it('разделяет корпуса, неполный уровень выше толщины, переходы сохраняют обе отметки', () => {
  const groups = siteReviewGroups(site);
  expect(groups.map((g) => g.sample.priority)).toEqual([0, 1, 2, 2, 2]);
  expect(groups[4]?.sample.item.row.grid).toBeNull();
  expect(groups[2]?.typical.map((m) => m.item.row.top_mm)).toEqual([3000, 6000]);
});

it('не переносит вывод на отдельный уровень или иной разрез', () => {
  const groups = siteReviewGroups({
    ...site,
    levels: [
      level(1),
      { ...level(2), separate: true },
      {
        ...level(3),
        height_evidence: { matched: true, pages: [9], notes: [], clear_mm: [], next_top_mm: 12000 },
      },
    ],
  });
  expect(groups).toHaveLength(3);
});
