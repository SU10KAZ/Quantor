import type {
  CadFrameReviewRead,
  CadMonolithFrameRead,
  CadMonolithSheetMasksRead,
} from '@quantor/api-client';
import { expect, it, vi } from 'vitest';
import { frameProposal, readProposals, reviewEntries } from './frame-proposal';

const original = [
  [
    [10, 10],
    [90, 10],
    [90, 90],
    [10, 90],
    [10, 10],
  ],
  [
    [60, 60],
    [70, 60],
    [70, 70],
    [60, 60],
  ],
];
const variant = [
  [
    [10, 10],
    [20, 10],
    [30, 12],
    [40, 10],
    [90, 10],
    [90, 90],
    [10, 90],
    [10, 10],
  ],
  original[1]!,
];
const frame: CadMonolithFrameRead = {
  comment: 'Край',
  snapshot_id: 'p',
  bbox_norm: [0.2, 0.05, 0.4, 0.15],
};
const masks: CadMonolithSheetMasksRead = {
  revision_id: 'r',
  page_index: 2,
  mask_status: 'needs_review',
  sheet_kind: 'slab',
  page_size_pt: [100, 100],
  rotation: 0,
  window_pt: null,
  elements: [{ id: 'm', element_class: 'slab', polygons_pt: [original] }],
};
const q = {
  schema: 'review.geometry.v1',
  check: 'geometry-verified',
  source: 'Проверка',
  pdf: 'e'.repeat(64),
  publication: 'p',
  revision: 'r',
  updatedAt: '2026-01-01T10:00:00.010100+00:00',
  page: 2,
  size: [100, 100],
  rotation: 0,
  index: 0,
  frame: frame.bbox_norm,
  maskId: 'm',
  kind: 'slab',
  original,
  variant,
};
const entry = { review_only: true, accepted: false, proposal: q };
const file = (data: unknown) =>
  Object.assign(new File(['x'], 'test.json'), { text: async () => JSON.stringify(data) });
const check = async (data: unknown, sheet = masks, remark = frame) =>
  frameProposal(
    await readProposals(file(data)),
    sheet,
    remark,
    0,
    q.pdf,
    'p',
    '2026-01-01T10:00:00.010100Z',
  );

it('показывает одну врезку, сохраняет остальные рёбра и отверстие', async () => {
  const result = await check([entry]);
  expect(result.original).toBe(masks.elements[0]);
  expect(result.candidate?.polygons_pt).toEqual([variant]);
  expect(masks.elements[0]?.polygons_pt).toEqual([original]);
  const rotated: CadMonolithFrameRead = { ...frame, bbox_norm: [0.85, 0.2, 0.95, 0.4] };
  expect(
    (
      await check(
        [{ ...entry, proposal: { ...q, rotation: 90, frame: rotated.bbox_norm } }],
        { ...masks, rotation: 90 },
        rotated,
      )
    ).candidate,
  ).toBeDefined();
});

it('отклоняет чужой срез, другой момент в пределах миллисекунды, дубли и закрытые замечания', async () => {
  for (const patch of [
    { pdf: 'f'.repeat(64) },
    { revision: 'other' },
    { publication: 'j' },
    { updatedAt: '2026-01-01T10:00:00.010101Z' },
    { page: 1 },
    { index: 1 },
    { kind: 'other' },
    { maskId: 'other' },
    { size: [200, 100] },
    { rotation: 90 },
    { frame: [0.1, 0.05, 0.4, 0.15] },
    { original: variant },
  ])
    expect((await check([{ ...entry, proposal: { ...q, ...patch } }])).candidate).toBeUndefined();
  for (const data of [
    [entry, entry],
    [{ ...entry, accepted: true }],
    [{ ...entry, review_only: false }],
    [],
  ])
    expect((await check(data)).candidate).toBeUndefined();
  expect(
    (await check([entry], { ...masks, elements: [...masks.elements, ...masks.elements] }))
      .candidate,
  ).toBeUndefined();
  for (const patch of [{ resolved: true }, { snapshot_id: null }, { snapshot_id: 'old' }])
    expect((await check([entry], masks, { ...frame, ...patch })).candidate).toBeUndefined();
});

it('исключает выход за рамку, сдвиг стыка, подмену выреза, разбиение прямой и самопересечение', async () => {
  for (const [ring, index, point] of [
    [0, 2, [30, 18]],
    [0, 1, [20, 11]],
    [0, 5, [85, 90]],
    [0, 2, [30, 10]],
    [1, 1, [75, 60]],
    [0, 2, [30, 9, 0]],
  ] as const) {
    const changed = structuredClone(variant);
    changed[ring]![index] = [...point];
    expect(
      (await check([{ ...entry, proposal: { ...q, variant: changed } }])).candidate,
    ).toBeUndefined();
  }
  const crossed = structuredClone(variant);
  crossed[0]!.splice(2, 1, [35, 12], [25, 12], [35, 9]);
  expect(
    (await check([{ ...entry, proposal: { ...q, variant: crossed } }])).candidate,
  ).toBeUndefined();
});

it('ограничивает размер до чтения и обрабатывает испорченный JSON', async () => {
  const text = vi.fn();
  expect(
    await readProposals(
      Object.assign(new File([new Uint8Array(1024 * 1024 + 1)], 'large'), { text }),
    ),
  ).toBeNull();
  expect(text).not.toHaveBeenCalled();
  expect(await readProposals(Object.assign(file(null), { text: async () => '{' }))).toBeNull();
});

const rect = (l: number, t: number, r: number, b: number) => [
  [l, t],
  [r, t],
  [r, b],
  [l, b],
  [l, t],
];
const cut = [
  [30, 30],
  [50, 30],
  [50, 50],
  [30, 50],
  [30, 42],
  [32, 42],
  [32, 37],
  [30, 37],
  [30, 30],
];
const reversed = [...cut.slice(3, -1), ...cut.slice(0, 4)].reverse();
const owner = {
  id: 'slab',
  ring: 1,
  original: [rect(5, 5, 95, 95), reversed, rect(70, 70, 80, 80)],
};
const slab = { id: owner.id, element_class: 'slab', polygons_pt: [owner.original] };
const hole = { id: 'cut', element_class: 'slab_hole', polygons_pt: [[cut]] };
const sheet = { ...masks, elements: [slab, hole] };
const remark: CadMonolithFrameRead = {
  ...frame,
  comment: 'Вырез',
  bbox_norm: [0.25, 0.25, 0.55, 0.55],
};
const opening = {
  ...q,
  schema: 'review.hole.v1',
  maskId: hole.id,
  kind: hole.element_class,
  frame: remark.bbox_norm,
  comment: remark.comment,
  owner,
  original: [cut],
  variant: [rect(30, 30, 50, 50)],
};
const holeEntry = { ...entry, proposal: opening };

it('для серверного выреза требует список рисков, запрещает material и проверяет привязку', () => {
  const parse = (patch: Record<string, unknown>, frame = remark) => {
    const response: CadFrameReviewRead = JSON.parse(
      JSON.stringify({
        status: 'ready',
        entries: [{ ...holeEntry, proposal: { ...opening, ...patch } }],
        holds: [],
      }),
    );
    return reviewEntries(response, sheet, [frame], q.pdf, 'p', q.updatedAt);
  };
  expect(parse({})).toBeNull();
  expect(parse({ risks: ['material'] })).toBeNull();
  expect(parse({ risks: [], kind: 'slab' })).toBeNull();
  expect(parse({ risks: [] }, { ...remark, edge_ids: ['edge'] })).toBeNull();
  expect(parse({ risks: [] }, { ...remark, snapshot_id: 'old' })).toBeNull();
  expect(parse({ risks: [] })).toHaveLength(1);
  const entries = parse({ risks: ['ink', 'seam'] });
  expect(frameProposal(entries, sheet, remark, 0, q.pdf, 'p', q.updatedAt).risks).toEqual([
    'ink',
    'seam',
  ]);
});

it('показывает только вырез при другом начале и направлении обхода у плиты', async () => {
  const saved = structuredClone(sheet);
  for (const [rotation, bbox_norm] of [
    [0, remark.bbox_norm],
    [90, [0.45, 0.25, 0.75, 0.55]],
    [180, [0.45, 0.45, 0.75, 0.75]],
    [270, [0.25, 0.45, 0.55, 0.75]],
  ] as const) {
    const result = await check(
      [
        { ...holeEntry, proposal: { ...opening, rotation, frame: bbox_norm } },
        { ...entry, proposal: { ...q, page: 1 } },
      ],
      { ...sheet, rotation },
      { ...remark, bbox_norm: [...bbox_norm] },
    );
    expect(result.original).toBe(hole);
    expect(result.candidate).toEqual({ ...hole, polygons_pt: [opening.variant] });
  }
  expect(sheet).toEqual(saved);
});

it('отклоняет чужую плиту, номер кольца, изменённый срез, другой вид и дубли', async () => {
  const duplicate = { ...slab, id: 'duplicate' };
  for (const elements of [
    [hole],
    [hole, slab, slab],
    [hole, slab, duplicate],
    [hole, slab, { ...hole, id: 'second' }],
    [hole, { ...slab, details: { roi: 2 } }],
    [hole, { ...slab, element_class: 'foundation' }],
    [hole, { ...slab, polygons_pt: [owner.original, owner.original] }],
    [hole, { ...slab, polygons_pt: [[rect(4, 5, 95, 95), reversed, rect(70, 70, 80, 80)]] }],
  ]) {
    expect((await check([holeEntry], { ...sheet, elements }, remark)).candidate).toBeUndefined();
  }
  for (const patch of [
    { id: 'other' },
    { ring: 0 },
    { ring: 2 },
    { ring: 3 },
    { original: [owner.original[0], cut] },
  ])
    expect(
      (
        await check(
          [{ ...holeEntry, proposal: { ...opening, owner: { ...owner, ...patch } } }],
          sheet,
          remark,
        )
      ).candidate,
    ).toBeUndefined();
  for (const patch of [{ comment: 'Другое' }, { edge_ids: ['1:1:0:2'] }])
    expect((await check([holeEntry], sheet, { ...remark, ...patch })).candidate).toBeUndefined();
  expect((await check([holeEntry, holeEntry], sheet, remark)).candidate).toBeUndefined();
  const repeated = { ...holeEntry, proposal: { ...opening, index: 1 } };
  expect((await check([holeEntry, repeated], sheet, remark)).candidate).toBeUndefined();
});

it('не совмещает вырез с зоной лестницы или спорного проёма', async () => {
  for (const element_class of ['stair_review', 'shaft_review']) {
    const zone = { id: 'zone', element_class, polygons_pt: [[rect(32, 32, 45, 45)]] };
    const data = { ...sheet, elements: [hole, slab, zone] };
    expect((await check([holeEntry], data, remark)).candidate).toBeUndefined();
    zone.polygons_pt = [[rect(55.01, 32, 65, 45)]];
    expect((await check([holeEntry], data, remark)).original).toBe(hole);
  }
});

it('проверяет рамку в своём виде и не допускает касания соседнего вида', async () => {
  const data = (roi: number, view: string, regions: number[][]) => ({
    ...sheet,
    elements: sheet.elements.map((e) => ({ ...e, details: { roi, view } })),
    plan_regions_norm: regions,
  });
  const region = [0.1, 0.1, 0.8, 0.8];
  for (const bad of [
    { ...sheet, plan_regions_norm: [region] },
    data(2, '2.2', [region]),
    data(1, '1.1', [region]),
    data(1, '2.1', [[0.1, 0.26, 0.8, 0.8]]),
    data(1, '2.1', [region, [0.55, 0.4, 0.9, 0.6]]),
  ])
    expect((await check([holeEntry], bad, remark)).candidate).toBeUndefined();
  expect(
    (await check([holeEntry], data(1, '2.1', [region, [0.56, 0.4, 0.9, 0.6]]), remark)).original,
  ).toBeDefined();
});

it('принимает только известные предупреждения, сохраняя проверку границы', async () => {
  const risks = ['material', 'ink', 'seam'];
  const input = { ...holeEntry, proposal: { ...opening, risks } };
  const result = await check([input], sheet, remark);
  expect(result.risks).toEqual(risks);
  expect(result.original).toBe(hole);
  expect((await check([input], sheet, { ...remark, resolved: true })).candidate).toBeUndefined();
  expect(
    await readProposals(file([{ ...input, proposal: { ...opening, risks: ['approved'] } }])),
  ).toBeNull();
});

it('проверяет весь контекст рамки, включая касание, пересечение и вложенность', async () => {
  for (const other of [
    rect(55, 35, 60, 40),
    rect(35, 12, 37, 78),
    rect(52, 52, 54, 54),
    rect(20, 20, 60, 60),
  ]) {
    const changed = { ...owner, original: [owner.original[0]!, reversed, other] };
    const data = { ...sheet, elements: [hole, { ...slab, polygons_pt: [changed.original] }] };
    expect(
      (await check([{ ...holeEntry, proposal: { ...opening, owner: changed } }], data, remark))
        .candidate,
    ).toBeUndefined();
  }
  for (const bbox_norm of [
    [0, 0, 1, 1],
    [0.3, 0.25, 0.55, 0.55],
    [0.2, 0.2, 0.9, 0.9],
  ] as const)
    expect(
      (
        await check([{ ...holeEntry, proposal: { ...opening, frame: bbox_norm } }], sheet, {
          ...remark,
          bbox_norm: [...bbox_norm],
        })
      ).candidate,
    ).toBeUndefined();
});

it('требует прямоугольник, изменение формы и взаимное покрытие от 80%', async () => {
  for (const ring of [
    rect(35, 30, 55, 50),
    rect(34.1, 30, 54, 50),
    rect(30, 30, 42, 50),
    rect(26, 26, 54, 54),
    cut,
    [
      [30, 30],
      [50, 31],
      [50, 50],
      [30, 50],
      [30, 30],
    ],
  ]) {
    expect(
      (await check([{ ...holeEntry, proposal: { ...opening, variant: [ring] } }], sheet, remark))
        .candidate,
    ).toBeUndefined();
  }
  const same = rect(30, 30, 50, 50);
  const changed = { ...owner, original: [owner.original[0]!, same] };
  expect(
    (
      await check(
        [{ ...holeEntry, proposal: { ...opening, original: [same], owner: changed } }],
        {
          ...sheet,
          elements: [
            { ...hole, polygons_pt: [[same]] },
            { ...slab, polygons_pt: [changed.original] },
          ],
        },
        remark,
      )
    ).candidate,
  ).toBeUndefined();
  const bypass = { ...q, kind: 'slab_hole' };
  expect(
    (
      await check([{ ...entry, proposal: bypass }], {
        ...masks,
        elements: [{ ...masks.elements[0]!, element_class: bypass.kind }],
      })
    ).candidate,
  ).toBeUndefined();
});

it('принимает ровно 80% на прямоугольном листе при любом повороте, отклоняет меньшую долю', async () => {
  const source = rect(40, 40, 45, 90);
  const bound = { ...owner, original: [rect(1, 1, 216, 172), source] };
  const elements = [
    { ...slab, polygons_pt: [bound.original] },
    { ...hole, polygons_pt: [[source]] },
  ];
  const bbox: CadMonolithFrameRead = { ...remark, bbox_norm: [0.06, 0.06, 0.94, 0.94] };
  for (const rotation of [0, 90, 180, 270]) {
    const size = rotation % 180 ? [173, 217] : [217, 173];
    for (const end of [43.9999, 44, 44.0001]) {
      const proposal = {
        ...opening,
        frame: bbox.bbox_norm,
        rotation,
        size,
        owner: bound,
        original: [source],
        variant: [rect(40, 40, end, 90)],
      };
      const result = await check(
        [{ ...holeEntry, proposal }],
        { ...sheet, elements, rotation, page_size_pt: size },
        bbox,
      );
      expect(!!result.original).toBe(end >= 44);
    }
  }
});
