import type {
  CadMonolithMaskElementRead as Mask,
  CadMonolithSheetMasksRead as Sheet,
} from '@quantor/api-client';
import { expect, it, vi } from 'vitest';
import type { DrawingText, RenderBackend } from '../viewer/backend';
import { type BeamCut, readBeamCuts } from './beam-cuts';
import { nominalShell } from './beam-sections';
import { buildFloor } from './building-viewer-floor';
import { schematicPlan, SHEET_WITH_BEAMS } from './mask-sheet-plan';
import { DEFAULT_MONOLITH_VISIBLE_LAYERS as layers } from './monolith-painter';

function rect(
  id: string,
  element_class: string,
  x: number,
  y: number,
  w: number,
  h: number,
  details: Record<string, unknown>,
): Mask {
  return {
    id,
    element_class,
    details,
    polygons_pt: [
      [
        [
          [x, y],
          [x + w, y],
          [x + w, y + h],
          [x, y + h],
        ],
      ],
    ],
  };
}
const slab = rect('slab', 'slab', 20, 100, 160, 100, { view: '4.1' });
const zone = rect('z', 'zone', 130, 140, 10, 10, {
  plate_top_mm: 5100,
  plate_mm: 200,
  top_mm: 5300,
});
const source = {
  section_source: 'own_label',
  label: '200×900(h)',
  label_pt: [50, 65, 75, 84],
  b_mm: 200,
  h_mm: 900,
  slab_t_mm: [200],
};
const beam = rect('bar', 'beam', 180, 55, 10, 55, source);
const continued = rect('more', 'beam', 180, 10, 10, 38, {
  ...source,
  section_source: null,
  h_mm: null,
  h_candidate_mm: 900,
  reason: 'no_own_label',
});
const base: Sheet = {
  revision_id: 'r',
  page_index: 4,
  mask_status: 'needs_review',
  sheet_kind: 'combined',
  rotation: 0,
  page_size_pt: [800, 400],
  window_pt: null,
  scale_confirmed: true,
  mm_per_pt: 20,
  elements: [slab, zone, beam, continued],
};
const elevated: BeamCut = {
  number: '9',
  levels: new Set([2900, 2700, 3200, 2300, 5100, 4900, 5400, 4500]),
  section: [200, 900],
  atSlab: false,
};
const build = (m = base, cuts: BeamCut[] = [elevated], alone = false) =>
  schematicPlan(m, SHEET_WITH_BEAMS, layers, alone, { cuts })!;
const word = (t: string, x: number, y: number): DrawingText => ({ t, x, y });
const current = [
  word('8(3)', 60, 180),
  word('8-8', 330, 20),
  word('320х600(h)', 340, 100),
  word('400 200', 345, 65),
  word('+5,100', 420, 70),
  word('+4,900', 420, 130),
  word('по9(2)', 90, 50),
  word('по9', 90, 150),
  word('Балка', 105, 72),
  word('200×900(h)', 105, 84),
];
const previous = [
  word('9(2)', 150, 200),
  word('9–9', 300, 50),
  word('200х900(h)', 350, 105),
  word('+5.400', 370, 120),
  word('+5.100', 310, 150),
  word('+4.900', 310, 180),
  word('+4.500', 310, 214),
];
const backend = (words: DrawingText[] = previous): RenderBackend => ({
  name: 'test',
  pageCount: 4,
  geometry: vi.fn(),
  render: vi.fn(),
  destroy: vi.fn(),
  drawingText: vi.fn(async (i: number) => (i === 3 ? current : words)),
});

it('читает локальный разрез и только проверенную ссылку на соседний лист', async () => {
  const reader = backend();
  const cuts = await readBeamCuts(reader, 3);
  expect(reader.drawingText).toHaveBeenNthCalledWith(1, 3);
  expect(reader.drawingText).toHaveBeenNthCalledWith(2, 2);
  expect(cuts.map((c) => c.number)).toEqual(['8', '9']);
  expect(cuts[1]?.crossing?.x).toBe(90);
  expect(build(base, cuts).sections.get('bar')?.top).toBe(5400);
  expect(await readBeamCuts(backend(previous.slice(1)), 3)).toHaveLength(1);
  const first = backend(current);
  expect((await readBeamCuts(first, 0)).map((c) => c.number)).toEqual(['8']);
  expect(first.drawingText).toHaveBeenCalledTimes(1);
});

it('высота включает плиту, метрический профиль и отметки сохраняются в изоляции', () => {
  const plan = build(),
    floor = plan.floors[0]!;
  expect(plan.zCenterMm).toBe(5100);
  expect(floor.slabBottom).toBeCloseTo(-0.2);
  expect(plan.sections.get('more')).toMatchObject({ height: 900, top: 5400, continuation: true });
  expect(build(base, [elevated], true).floors[0]?.maskBeams).toEqual(floor.maskBeams);
  const mesh = buildFloor(floor, 0)!.meshes.get('beam')!;
  mesh.geometry.computeBoundingBox();
  expect(mesh.geometry.boundingBox!.min.y).toBeCloseTo(-0.6);
  expect(mesh.geometry.boundingBox!.max.y).toBeCloseTo(0.3);
  expect(mesh.geometry.boundingBox!.max.x - mesh.geometry.boundingBox!.min.x).toBeCloseTo(0.2);
  expect(floor.volumeTop).toBeCloseTo(0.3);
  expect(plan.size.height).toBeCloseTo(0.9);
});

it('у рядовой балки вниз выступает только часть ниже плиты', async () => {
  const b = rect('flat', 'beam', 40, 100, 80, 16, {
    ...source,
    label: '320х600(h)',
    b_mm: 320,
    h_mm: 600,
  });
  const m = { ...base, elements: [slab, zone, b] };
  const plan = build(m, await readBeamCuts(backend(), 3));
  expect(plan.sections.get('flat')?.top).toBe(5100);
  expect(plan.floors[0]?.maskBeams?.[0]).toMatchObject({ top: 0, depth: 0.6 });
});

it.each([
  { h_candidate_mm: 800 },
  { reason: 'labels_conflict' },
  { label_pt: [51, 65, 75, 84] },
  { b_mm: 220 },
  { section_source: 'other' },
])('не переносит сечение на чужую или спорную маску %o', (change) => {
  const m = {
    ...base,
    elements: [slab, zone, beam, { ...continued, details: { ...continued.details, ...change } }],
  };
  expect(build(m).sections.has('more')).toBe(false);
  expect(build(m).floors[0]?.maskBeams?.[1]?.depth).toBeNull();
});

it('не выбирает отметки при конфликте, пересечении с локальной зоной и непроверенном масштабе', () => {
  expect(
    build(base, [elevated, { ...elevated, number: '11' }]).sections.get('bar')?.top,
  ).toBeUndefined();
  expect(build({ ...base, scale_confirmed: false }).sections.size).toBe(0);
  const extra = rect('zone2', 'zone', 179, 70, 30, 30, zone.details ?? {});
  const plan = build({ ...base, elements: [...base.elements, extra] });
  expect(plan.sections.get('bar')?.top).toBeUndefined();
  expect(plan.sections.get('more')?.top).toBe(5400);
  expect(
    build(base, [{ ...elevated, levels: new Set([2900, 2700, 3200, 2300]) }]).sections.get('bar')
      ?.top,
  ).toBeUndefined();
});

it('сохраняет переменную ширину, высоту из подписи и криволинейный контур', () => {
  const b = { ...beam, details: { ...source, label: '150...350х900(h)', b_mm: 260 } };
  const plan = build({ ...base, elements: [slab, zone, b] }, [
    { ...elevated, section: [150, 900], widthEnd: 350 },
  ]);
  expect(plan.sections.get('bar')).toMatchObject({ range: { start: 150, end: 350 }, top: 5400 });
  const contour = [
    [0, 0],
    [1, 0.3],
    [0.6, 1],
    [0.55, 0.9],
    [0.85, 0.3],
  ] as const;
  expect(nominalShell([...contour], 200)).toEqual(contour);
});

it('ступень направлена наружу, пролёт без маски разрывается на опоре и не дублирует готовый контур', async () => {
  const left = rect('outside', 'beam', 20, 100, 30, 80, {
    ...source,
    label: '600х600(h)',
    b_mm: 600,
    h_mm: 600,
    label_pt: [10, 130, 30, 138],
  });
  const post = rect('post', 'vertical', 120, 100, 15, 20, {});
  const words = [
    word('7(3)', 65, 145),
    word('7', 10, 145),
    word('7-7', 660, 20),
    word('200 400', 625, 130),
    word('600', 650, 150),
    word('+5,100', 620, 40),
    word('+4,900', 640, 70),
    word('+5,400', 690, 60),
    word('+4,500', 700, 120),
  ];
  const reader = backend();
  reader.drawingText = async (i) => (i === 3 ? [...current, ...words] : previous);
  const cuts = await readBeamCuts(reader, 3);
  const m = { ...base, elements: [...base.elements, left, post] };
  const plan = build(m, cuts);
  const parts = plan.floors[0]!.maskBeams!;
  const edge = parts.filter((b) => b.id === 'outside');
  expect(edge).toHaveLength(2);
  expect(edge[1]).toMatchObject({ top: 0.3, depth: 0.3 });
  expect(edge[1]!.shell[0]![0]).toBeCloseTo(edge[0]!.shell[0]![0]);
  expect(edge[1]!.shell[1]![0] - edge[1]!.shell[0]![0]).toBeCloseTo(0.2);
  expect(parts.filter((b) => b.id === 'pdf-cut-9')).toHaveLength(2);
  expect(plan.sections.get('pdf-cut-9')).toMatchObject({
    previewOnly: true,
    top: 5400,
    height: 900,
  });
  expect(m.elements).toHaveLength(6);
  const exists = rect('real', 'beam', 50, 100, 70, 10, source);
  expect(build({ ...m, elements: [...m.elements, exists] }, cuts).sections.has('pdf-cut-9')).toBe(
    false,
  );
  expect(build({ ...m, elements: [...base.elements, left] }, cuts).sections.has('pdf-cut-9')).toBe(
    false,
  );
});
