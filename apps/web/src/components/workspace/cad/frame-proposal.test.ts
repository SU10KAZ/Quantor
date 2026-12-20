import type { CadMonolithFrameRead, CadMonolithSheetMasksRead } from '@quantor/api-client';
import { expect, it, vi } from 'vitest';
import { frameProposal, readProposals } from './frame-proposal';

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
