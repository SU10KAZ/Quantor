import type {
  CadMonolithFrameRead,
  CadMonolithMaskElementRead,
  CadMonolithSheetMasksRead,
} from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import { answersOf, questions, unanswered, targetBox } from './ifc-questions';
import { ifcGuide } from './ifc-guide';
import { reviewSteps } from './manual-mask-review';

const element = (
  id: string,
  element_class: string,
  details: Record<string, unknown> = {},
  x = 1,
): CadMonolithMaskElementRead => ({
  id,
  element_class,
  details: { view: '1.1', ...details },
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

const sheet = (patch: Partial<CadMonolithSheetMasksRead> = {}): CadMonolithSheetMasksRead => ({
  page_index: 1,
  revision_id: 'r',
  page_size_pt: [100, 100],
  rotation: 0,
  mask_status: 'pending',
  sheet_kind: 'plan',
  window_pt: null,
  axes: { x_pt: { A: 0, C: 20, B: 10 }, y_pt: { '1': 0, '2': 10 } },
  mm_per_pt: 10,
  scale_confirmed: true,
  elements: [],
  ...patch,
});

const ids = (masks: CadMonolithSheetMasksRead) =>
  ifcGuide(masks).map((step) => step.targets.map((target) => target.id));
const hint = (masks: CadMonolithSheetMasksRead, index: number) =>
  ifcGuide(masks)[index]?.hint ?? '';

describe('Пошаговая проверка IFC', () => {
  it('сохраняет четыре шага и порядок даже на пустом листе', () => {
    const steps = ifcGuide(sheet());
    expect(steps).toHaveLength(4);
    expect(steps.map((step) => step.title)).toEqual(reviewSteps.map((step) => step.title));
    expect(steps.every((step) => step.hint && !step.targets.length)).toBe(true);
  });

  it('раскладывает места по слоям, лестничные и нераспределённые идут в последний шаг', () => {
    const masks = sheet({
      elements: [
        element('slab', 'slab', { reason: 'slab_edge_gap' }),
        element('shaft', 'shaft_review'),
        element('flight', 'shaft_review', { opening_review: 'stairs' }),
        element('wall', 'wall', { reason: 'edge_cut' }),
        element('far', 'review', { origin: 'vertical', reason: 'outside_grid' }),
        element('stair', 'stair_review'),
        element('unknown', 'something', { reason: 'narrow_gap' }),
      ],
    });
    const [axes, slabs, verticals, disputed] = ids(masks);
    expect(axes).toEqual([]);
    expect(slabs).toEqual(['slab', 'shaft']);
    expect(verticals).toEqual(['far', 'wall']);
    expect(disputed).toHaveLength(3);
    expect(disputed).toEqual(expect.arrayContaining(['flight', 'stair', 'unknown']));
  });

  it('берёт все повторы и исключения, без выборочной сверки и повторов id', () => {
    const small = { reason: 'small_component', mm: 200 };
    const masks = sheet({
      elements: [
        element('a', 'review', { ...small, mm: 150 }, 1),
        element('b', 'review', small, 4),
        element('c', 'review', small, 7),
        element('c', 'review', small, 7),
        element('plain', 'slab'),
      ],
    });
    expect(ids(masks)).toEqual([[], [], [], ['b', 'c', 'a']]);
    expect(ifcGuide(masks)[3]?.targets[0]).toEqual({
      index: 1,
      id: 'b',
      cause: 'Малая часть контура',
      detail: 'A–B / 1–2 · 200 мм',
    });
  });

  it('одинаковый id не склеивает разные причины, виды и участки', () => {
    const a = element('same', 'beam', { reason: 'no_height' });
    const masks = sheet({
      elements: [
        a,
        { ...a },
        element('same', 'beam', { reason: 'open_end' }),
        element('same', 'beam', { reason: 'no_height', view: '1.2' }),
        element('same', 'beam', { reason: 'no_height' }, 9),
      ],
    });
    expect(
      ifcGuide(masks)
        .flatMap((s) => s.targets.map((t) => t.index))
        .sort(),
    ).toEqual([0, 2, 3, 4]);
  });

  it('прямо говорит, что место по осям не определено', () => {
    const masks = sheet({ axes: null, elements: [element('e', 'stair_review')] });
    expect(ifcGuide(masks)[3]?.targets[0]?.detail).toBe('Место по осям не определено');
  });

  it('называет крайние оси по положению и учитывает их отсутствие', () => {
    expect(hint(sheet(), 0)).toContain('крайние оси A и C, 1 и 2');
    expect(hint(sheet({ axes: null }), 0)).toContain('Оси на листе не распознаны');
    const partial = sheet({
      region_grids: [
        { roi: 1, building: null, axes: { x_pt: { '1': 0, '2': 5 } }, warnings: [] },
        { roi: 2, building: null, axes: null, warnings: [] },
      ],
    });
    expect(hint(partial, 0)).toContain('крайние оси каждого вида');
    expect(hint(partial, 0)).toContain('Не у всех видов распознаны оси');
  });

  it('различает подтверждённый, неподтверждённый и неизвестный масштаб', () => {
    expect(hint(sheet(), 0)).toContain('Масштаб подтверждён');
    expect(hint(sheet({ scale_confirmed: false }), 0)).toContain('Масштаб не подтверждён');
    expect(hint(sheet({ mm_per_pt: null }), 0)).toContain('Масштаб не определён');
  });

  it('подсказывает только по найденным типам элементов', () => {
    const empty = sheet();
    expect(hint(empty, 1)).toContain('Контура плиты на листе нет');
    expect(hint(empty, 2)).toContain('Контуров стен и колонн на листе нет');
    expect(hint(empty, 3)).toContain('Лестницы на листе не выделены');

    const filled = sheet({
      elements: [
        element('s', 'slab'),
        element('h', 'slab_hole'),
        element('b', 'beam'),
        element('c', 'column'),
        element('st', 'stair_review'),
      ],
    });
    expect(hint(filled, 1)).toContain('Обойдите край плиты');
    expect(hint(filled, 1)).toContain('балок');
    expect(hint(filled, 1)).not.toContain('капителей');
    expect(hint(filled, 2)).toContain('колонн');
    expect(hint(filled, 2)).not.toContain('концы стен');
    expect(hint(filled, 3)).toContain('Лестницы может не быть в 3D');
  });
});

it('исключает повтор рамки и новый комментарий-ответ до смены публикации', () => {
  const frame: CadMonolithFrameRead = {
    comment: 'Торец',
    snapshot_id: 'p',
    bbox_norm: [0, 0, 0.2, 0.3],
    edge_ids: [],
  };
  const row = {
    page_index: 1,
    revision_id: 'r',
    review_frames: [
      frame,
      { ...frame },
      { ...frame, comment: 'Высота' },
      { ...frame, resolved: true },
      { ...frame, comment: 'Другая балка', bbox_norm: [0, 0, 0.5, 0.5] },
    ],
    guide_progress: { snapshot_id: 'p', version: 2, answers: { 'mask:0': 1, 'step:0': 0 } },
  } satisfies Parameters<typeof questions>[1];
  const data = sheet({ elements: [element('B1', 'beam', { reason: 'no_height' })] });
  const stops = questions(data, row, 'p');
  expect(stops.filter((s) => s.frame !== undefined).map((s) => s.frame)).toEqual([2, 4]);
  expect(unanswered(stops, answersOf(row, 'p'))?.key).toBe('frame:2');
  expect(questions(data, row, 'p2')[0]?.key).toBe('frame:0');
  expect(answersOf(row, 'p2')).toEqual({});
  expect(questions(data, { ...row, revision_id: 'other' }, 'p')).toEqual([]);
  expect(questions(data, { ...row, page_index: 2 }, 'p')).toEqual([]);
});

it('не выделяет произвольный контур при совпадении идентификатора на разных участках', () => {
  const first = element('B1', 'beam');
  expect(targetBox(sheet({ elements: [first, element('B1', 'beam', {}, 44)] }), 'B1')).toBeNull();
  expect(targetBox(sheet({ elements: [first, { ...first }] }), 'B1')).not.toBeNull();
});
