import type { CadMonolithSheetMasksRead } from '@quantor/api-client';
import { describe, expect, it, vi } from 'vitest';

import type { SheetPlacement } from '@/lib/viewer/coordinates';
import { withMaskReview } from '@/lib/viewer/mask-review';

import { reviewSteps } from './manual-mask-review';
import { sheetViews } from './mask-sheet-plan';
import {
  classifyMonolithLayer,
  createMonolithPainter,
  createPlanPainter,
  DEFAULT_MONOLITH_VISIBLE_LAYERS,
  MONOLITH_LAYERS,
  maskLayer,
  monolithAxisLines,
  normalizeMonolithPoint,
} from './monolith-painter';
import { stairHoleIds } from './stair-captions';

interface IMockContext {
  readonly context: CanvasRenderingContext2D;
  readonly fillCalls: string[];
  readonly strokeCalls: number;
  readonly clearRect: ReturnType<typeof vi.fn>;
  readonly fill: ReturnType<typeof vi.fn>;
  readonly stroke: ReturnType<typeof vi.fn>;
  readonly moveTo: ReturnType<typeof vi.fn>;
  readonly lineTo: ReturnType<typeof vi.fn>;
  readonly closePath: ReturnType<typeof vi.fn>;
  readonly beginPath: ReturnType<typeof vi.fn>;
  readonly rect: ReturnType<typeof vi.fn>;
  readonly setLineDash: ReturnType<typeof vi.fn>;
  readonly arc: ReturnType<typeof vi.fn>;
  readonly fillText: ReturnType<typeof vi.fn>;
  readonly strokeText: ReturnType<typeof vi.fn>;
  readonly fillStyles: string[];
}

const mockContext = (): IMockContext => {
  const fillCalls: string[] = [];
  const fillStyles: string[] = [];
  let currentFillStyle = '';

  const clearRect = vi.fn();
  const beginPath = vi.fn();
  const moveTo = vi.fn();
  const lineTo = vi.fn();
  const closePath = vi.fn();
  const rect = vi.fn();
  const setLineDash = vi.fn();
  const arc = vi.fn();
  const fillText = vi.fn();
  const strokeText = vi.fn();
  const fill = vi.fn((rule?: CanvasFillRule) => {
    fillCalls.push(rule ?? 'nonzero');
    fillStyles.push(currentFillStyle);
  });
  const stroke = vi.fn();

  const ctx = {
    canvas: { width: 1000, height: 800 },
    setTransform: vi.fn(),
    clearRect,
    save: vi.fn(),
    restore: vi.fn(),
    beginPath,
    rect,
    clip: vi.fn(),
    scale: vi.fn(),
    moveTo,
    lineTo,
    closePath,
    setLineDash,
    arc,
    fillText,
    strokeText,
    fill,
    stroke,
    lineWidth: 1,
    lineJoin: 'miter',
    globalAlpha: 1,
    strokeStyle: '',
    font: '',
    textAlign: 'start',
    textBaseline: 'alphabetic',
    get fillStyle() {
      return currentFillStyle;
    },
    set fillStyle(value: string) {
      currentFillStyle = value;
    },
  } as unknown as CanvasRenderingContext2D;

  return {
    context: ctx,
    fillCalls,
    get strokeCalls() {
      return stroke.mock.calls.length;
    },
    clearRect,
    fill,
    stroke,
    moveTo,
    lineTo,
    closePath,
    beginPath,
    rect,
    setLineDash,
    arc,
    fillText,
    strokeText,
    fillStyles,
  };
};

const PLACEMENT: SheetPlacement = {
  x: 100,
  y: 50,
  width: 800,
  height: 400,
  rotation: 0,
};

describe('Проверка масок', () => {
  const style = { fill: '#fff', stroke: '#111' };
  const polygon = (x: number) => ({
    bounds: [x, 0, x + 0.001, 0.01] as const,
    rings: [[x, 0, x + 0.001, 0, x, 0.01]],
  });
  const painter = createPlanPainter(
    [
      { kind: 'slab', style, polygons: [polygon(0)] },
      { kind: 'only_here', style, polygons: [polygon(0.5)] },
    ],
    { clear: true },
  );

  it('показывает только реальные расхождения и не меняет обычное рисование', () => {
    const mock = mockContext();
    expect(painter.hasDifferences).toBe(true);
    withMaskReview(painter, { mode: 'differences', thin: false }).paint(
      mock.context,
      PLACEMENT,
      1,
      null,
    );
    expect(mock.moveTo.mock.calls).toEqual([[500, 50]]);
    painter.paint(mock.context, PLACEMENT, 1, null);
    expect(mock.fillCalls).toEqual(['evenodd', 'evenodd', 'evenodd']);
  });

  it.each([1, 1.5, 2])('контур в один физический пиксель при DPR %s', (ratio) => {
    const mock = mockContext();
    withMaskReview(painter, { mode: 'outline', thin: true }).paint(
      mock.context,
      PLACEMENT,
      ratio,
      null,
    );
    expect(mock.context.lineWidth * ratio).toBe(1);
    expect(mock.fill).not.toHaveBeenCalled();
    expect(mock.stroke).toHaveBeenCalledTimes(2);
  });

  it('индекс не дублирует полигоны на пересечении полос и сохраняет порядок', () => {
    const polygons = Array.from({ length: 5000 }, (_, i) => polygon((4999 - i) / 5000));
    const indexed = createPlanPainter([{ style, polygons }], { clear: true });
    const mock = mockContext();
    const strip = { x: 400, y: 50, width: 10, height: 20 };
    indexed.paint(mock.context, PLACEMENT, 1, [strip, strip]);
    const xs = polygons
      .map(({ bounds }) => 100 + bounds[0] * 800)
      .filter((x) => x + 0.8 >= 396 && x <= 414);
    expect(mock.moveTo.mock.calls.map(([x]) => x)).toEqual(xs);
    expect(indexed.touches(PLACEMENT, 1, [strip])).toBe(true);
    expect(indexed.touches(PLACEMENT, 1, [{ ...strip, y: 200 }])).toBe(false);
  });
});

const sampleMasks = (rotation = 0): CadMonolithSheetMasksRead => ({
  revision_id: 'rev-1',
  page_index: 87,
  sheet_kind: 'horizontal',
  mask_status: 'ready',
  page_size_pt: [1000, 500],
  rotation,
  window_pt: null,
  elements: [
    {
      id: 'el-slab',
      element_class: 'slab',
      area_m2: 120,
      polygons_pt: [
        [
          // Внешний контур плиты
          [
            [100, 50],
            [900, 50],
            [900, 450],
            [100, 450],
          ],
          // Внутренний проём в плите
          [
            [400, 150],
            [600, 150],
            [600, 350],
            [400, 350],
          ],
        ],
      ],
    },
    {
      id: 'el-hole',
      element_class: 'slab_hole',
      area_m2: 10,
      polygons_pt: [
        [
          [
            [400, 150],
            [600, 150],
            [600, 350],
            [400, 350],
          ],
        ],
      ],
    },
    {
      id: 'el-col',
      element_class: 'column',
      area_m2: 0.25,
      polygons_pt: [
        [
          [
            [200, 100],
            [250, 100],
            [250, 150],
            [200, 150],
          ],
        ],
      ],
    },
  ],
});

describe('normalizeMonolithPoint', () => {
  it('нормализует координаты при rotation=0', () => {
    const [u, v] = normalizeMonolithPoint(250, 100, 1000, 500, 0);
    expect(u).toBeCloseTo(0.25, 6);
    expect(v).toBeCloseTo(0.2, 6);
  });

  it('нормализует координаты при rotation=90 (контрольный пример p87)', () => {
    const [u, v] = normalizeMonolithPoint(180, 2414, 2591, 1417, 90);
    expect(u).toBeCloseTo((2591 - 2414) / 2591, 6);
    expect(v).toBeCloseTo(180 / 1417, 6);
    expect(u).toBeCloseTo(0.0683, 3);
    expect(v).toBeCloseTo(0.127, 3);
  });

  it('нормализует координаты при rotation=180', () => {
    const [u, v] = normalizeMonolithPoint(200, 100, 1000, 500, 180);
    expect(u).toBeCloseTo(0.8, 6);
    expect(v).toBeCloseTo(0.8, 6);
  });

  it('нормализует координаты при rotation=270 и -90', () => {
    const [u1, v1] = normalizeMonolithPoint(100, 300, 1000, 500, 270);
    expect(u1).toBeCloseTo(0.3, 6);
    expect(v1).toBeCloseTo(0.8, 6);

    const [u2, v2] = normalizeMonolithPoint(100, 300, 1000, 500, -90);
    expect(u2).toBeCloseTo(u1, 6);
    expect(v2).toBeCloseTo(v1, 6);
  });
});

describe('classifyMonolithLayer', () => {
  it('раскладывает классы элементов по слоям', () => {
    expect(classifyMonolithLayer('slab')).toBe('slab');
    expect(classifyMonolithLayer('foundation')).toBe('slab');
    expect(classifyMonolithLayer('slab_hole')).toBe('slab_hole');
    expect(classifyMonolithLayer('shaft_review')).toBe('shaft_review');
    expect(DEFAULT_MONOLITH_VISIBLE_LAYERS.shaft_review).toBe(true);
    expect(classifyMonolithLayer('side_slab')).toBe('slab');
    expect(classifyMonolithLayer('opening')).toBe('slab_hole');
    expect(classifyMonolithLayer('column')).toBe('column');
    expect(classifyMonolithLayer('pillar')).toBe('column');
    expect(classifyMonolithLayer('wall')).toBe('wall');
    expect(classifyMonolithLayer('core')).toBe('wall');
    expect(classifyMonolithLayer('beam')).toBe('beam');
  });
});

describe('monolithAxisLines', () => {
  it('рисует наклонную сетку под её углом и обрезает по рамке вида', () => {
    const base = sampleMasks(0);
    const [width = 0, height = 0] = base.page_size_pt;
    const masks: CadMonolithSheetMasksRead = {
      ...base,
      window_pt: null,
      plan_regions_norm: [[0.1, 0.1, 0.9, 0.9]],
      region_grids: [
        {
          roi: 1,
          building: null,
          axes: {
            x_pt: { '7/1': 0.4 * width, '7/2': 0.6 * width },
            y_pt: { А: 0.3 * height, Б: 0.5 * height },
            tilt_deg: 12,
          },
          warnings: [],
        },
      ],
    };
    const lines = monolithAxisLines(masks);
    expect(lines.map(({ label }) => label)).toEqual(['7/1', '7/2', 'А', 'Б']);
    const angle = (12 * Math.PI) / 180;
    for (const { label, u0, v0, u1, v1 } of lines) {
      for (const [u, v] of [
        [u0, v0],
        [u1, v1],
      ] as const) {
        const [x, y] = [u * width, v * height];
        const place = label.startsWith('7')
          ? x * Math.cos(angle) + y * Math.sin(angle)
          : y * Math.cos(angle) - x * Math.sin(angle);
        const axes = masks.region_grids?.[0]?.axes;
        expect(place).toBeCloseTo({ ...axes?.x_pt, ...axes?.y_pt }[label] ?? NaN, 6);
        expect(Math.min(u, v)).toBeGreaterThanOrEqual(0.1 - 1e-9);
        expect(Math.max(u, v)).toBeLessThanOrEqual(0.9 + 1e-9);
      }
    }
  });

  it('берёт сетку листа, если сетка единственного вида прочитана по схеме-ключу', () => {
    const base = sampleMasks(0);
    const [width = 0, height = 0] = base.page_size_pt;
    const masks: CadMonolithSheetMasksRead = {
      ...base,
      scale_confirmed: true,
      axes: { x_pt: { '5/1': 0.2 * width, '5/2': 0.5 * width }, y_pt: { '5/А': 0.4 * height } },
      plan_regions_norm: [[0.1, 0.1, 0.9, 0.9]],
      region_grids: [
        { roi: 1, building: null, axes: { x_pt: { '3': 0.8 * width }, y_pt: {} }, warnings: [] },
      ],
    };
    const labels = (view: CadMonolithSheetMasksRead) =>
      monolithAxisLines(view).map(({ label }) => label);
    expect(labels(masks)).toEqual(['5/1', '5/2', '5/А']);
    expect(labels({ ...masks, scale_confirmed: false })).toEqual(['3']);
    expect(
      labels({
        ...masks,
        region_grids: [
          { roi: 1, building: null, axes: { x_pt: { '5/1': 0.2 * width } }, warnings: [] },
        ],
      }),
    ).toEqual(['5/1']);
  });

  it('показывает общую ось и выносы до марок только своего вида без повторного поворота', () => {
    const masks: CadMonolithSheetMasksRead = {
      ...sampleMasks(90),
      plan_regions_norm: [
        [0, 0, 0.6, 1],
        [0.6, 0, 1, 1],
      ],
      region_grids: [
        { roi: 1, building: '1', axes: { x_pt: { '1/1': 800 }, rotation_deg: 90 }, warnings: [] },
        { roi: 2, building: '1', axes: { x_pt: { '1/1': 200 }, rotation_deg: 90 }, warnings: [] },
      ],
      axis_spans: [
        { roi: 1, label: '1/1', start: [0.2, 0.1], end: [0.2, 0.9], paired: true },
        { roi: 1, label: 'А', start: [0.05, 0.4], end: [0.55, 0.4], paired: true },
        { roi: 1, label: 'Б/1', start: [0.05, 0.6], end: [0.35, 0.6], paired: false },
        { roi: 1, label: 'В', start: [0.05, 0.2], end: [0.85, 0.2], paired: true },
      ],
    };
    expect(monolithAxisLines(masks).map(({ label, bounds }) => [label, bounds])).toEqual([
      ['1/1', [0.8, 0, 0.8, 1]],
      ['1/1', [0.2, 0.1, 0.2, 0.9]],
      ['А', [0.05, 0.4, 0.55, 0.4]],
      ['Б/1', [0.05, 0.6, 0.35, 0.6]],
    ]);
    const mock = mockContext();
    createMonolithPainter(
      { masks, visibleLayers: DEFAULT_MONOLITH_VISIBLE_LAYERS },
      { clear: true },
    ).paint(mock.context, PLACEMENT, 1, null);
    expect(mock.fillText.mock.calls.map(([label]) => label)).toEqual([
      '1/1',
      '1/1',
      '1/1',
      'А',
      'А',
      'Б/1',
    ]);
  });

  it('ограничивает сетки визуальными рамками после поворота и не дублирует оси листа', () => {
    const masks: CadMonolithSheetMasksRead = {
      ...sampleMasks(90),
      axes: { x_pt: { legacy: 250 } },
      plan_regions_norm: [
        [0.1, 0.1, 0.5, 0.7],
        [0.6, 0.2, 0.9, 0.9],
      ],
      region_grids: [
        { roi: 1, building: '1', axes: { x_pt: { A: 200 } }, warnings: [] },
        {
          roi: 2,
          building: '2',
          axes: { x_pt: { A: 250, B: 100 }, rotation_deg: 90 },
          warnings: [],
        },
        { roi: 2, building: null, axes: null, warnings: ['Нет ряда'] },
      ],
    };
    expect(monolithAxisLines(masks).map(({ label, bounds }) => [label, bounds])).toEqual([
      ['A', [0.1, 0.4, 0.5, 0.4]],
      ['A', [0.75, 0.2, 0.75, 0.9]],
      ['B', [0.9, 0.2, 0.9, 0.9]],
    ]);
    expect(monolithAxisLines({ ...masks, plan_regions_norm: [] })).toEqual([]);
  });
});

describe('createMonolithPainter', () => {
  it('показывает растровую лестницу только на шаге сверки, без проёма и 3D', () => {
    const data = sampleMasks(0);
    const stair = {
      id: 'break',
      element_class: 'stair_review',
      polygons_pt: data.elements[1]?.polygons_pt ?? [],
      details: { view: '87.1', accepted: false, source: 'raster_break' },
    };
    const masks = { ...data, elements: [stair] };
    expect(sheetViews(masks)).toEqual([]);
    expect(reviewSteps.map((step) => step.layers.includes(maskLayer(stair)))).toEqual([
      false,
      false,
      false,
      true,
    ]);
    const mock = mockContext();
    const painter = createMonolithPainter(
      { masks, visibleLayers: DEFAULT_MONOLITH_VISIBLE_LAYERS },
      { clear: true },
    );
    expect(painter.hasDifferences).toBe(true);
    painter.paint(mock.context, PLACEMENT, 1, null);
    expect(mock.stroke).toHaveBeenCalledOnce();
    expect(mock.setLineDash).toHaveBeenCalledWith([6, 3]);
  });

  it('подписывает зону лестницы и лежащий в ней проём, не меняя класс проёма', () => {
    const data = sampleMasks(0);
    const box = (x: number, y: number, u: number, v: number) => [
      [
        [
          [x, y],
          [u, y],
          [u, v],
          [x, v],
          [x, y],
        ],
      ],
    ];
    const element = (id: string, element_class: string, roi: number, xy: number[][][][]) => ({
      id,
      element_class,
      polygons_pt: xy,
      details: { roi },
    });
    const zone = element('zone', 'stair_review', 1, box(400, 100, 600, 300));
    // Внутри зоны, наполовину вне её, большей частью вне и в другом виде.
    const inside = element('inside', 'slab_hole', 1, box(450, 150, 550, 200));
    const half = element('half', 'slab_hole', 1, box(550, 200, 650, 250));
    const mostlyOut = element('out', 'slab_hole', 1, box(580, 100, 680, 150));
    const otherView = element('other', 'slab_hole', 2, box(450, 220, 550, 260));
    const elements = [zone, inside, half, mostlyOut, otherView];
    expect([...stairHoleIds(elements, (el) => el.element_class === 'slab_hole')]).toEqual([
      'inside',
      'half',
    ]);
    expect(maskLayer(inside)).toBe('slab_hole');

    const labels = (hidden: Partial<typeof DEFAULT_MONOLITH_VISIBLE_LAYERS> = {}) => {
      const mock = mockContext();
      createMonolithPainter(
        {
          masks: { ...data, elements },
          visibleLayers: { ...DEFAULT_MONOLITH_VISIBLE_LAYERS, ...hidden },
        },
        { clear: true },
      ).paint(mock.context, PLACEMENT, 1, null);
      return mock.fillText.mock.calls.map(([label]) => label);
    };
    expect(labels()).toEqual([
      'Лестница · на проверку',
      'Вероятно, лестница',
      'Вероятно, лестница',
    ]);
    expect(labels({ stair_review: false })).toEqual(['Вероятно, лестница', 'Вероятно, лестница']);
    expect(labels({ slab_hole: false })).toEqual(['Лестница · на проверку']);
  });

  it('пишет подписи лестниц тёмным с белой обводкой, контраст не ниже 4,5:1', () => {
    const data = sampleMasks(0);
    const ring = (x: number, y: number, u: number, v: number) => [
      [
        [
          [x, y],
          [u, y],
          [u, v],
          [x, v],
          [x, y],
        ],
      ],
    ];
    const elements = [
      {
        id: 'zone',
        element_class: 'stair_review',
        polygons_pt: ring(400, 100, 600, 300),
        details: { roi: 1 },
      },
      {
        id: 'hole',
        element_class: 'slab_hole',
        polygons_pt: ring(450, 150, 550, 200),
        details: { roi: 1 },
      },
    ];
    const mock = mockContext();
    const calls: { kind: string; text: unknown; color: string; width: number }[] = [];
    mock.strokeText.mockImplementation((text: unknown) => {
      const { strokeStyle, lineWidth } = mock.context;
      calls.push({ kind: 'halo', text, color: String(strokeStyle), width: lineWidth });
    });
    mock.fillText.mockImplementation((text: unknown) => {
      calls.push({ kind: 'text', text, color: String(mock.context.fillStyle), width: 0 });
    });
    createMonolithPainter(
      { masks: { ...data, elements }, visibleLayers: DEFAULT_MONOLITH_VISIBLE_LAYERS },
      { clear: true },
    ).paint(mock.context, PLACEMENT, 1, null);

    expect(calls.map(({ kind, text }) => [kind, text])).toEqual([
      ['halo', 'Лестница · на проверку'],
      ['text', 'Лестница · на проверку'],
      ['halo', 'Вероятно, лестница'],
      ['text', 'Вероятно, лестница'],
    ]);
    expect(mock.context.font).toBe('600 10px sans-serif');

    const channels = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
    const luminance = (rgb: number[]) => {
      const [r = 0, g = 0, b = 0] = rgb.map((v) =>
        v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4,
      );
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const contrast = (a: number[], b: number[]) => {
      const [low = 0, high = 0] = [luminance(a), luminance(b)].sort((x, y) => x - y);
      return (high + 0.05) / (low + 0.05);
    };
    const onWhite = (rgba: string) => {
      const [r = 0, g = 0, b = 0, alpha = 1] = (rgba.match(/[\d.]+/g) ?? []).map(Number);
      return [r, g, b].map((v) => v * alpha + 255 * (1 - alpha));
    };
    const fills = MONOLITH_LAYERS.filter(
      (layer) => layer.key === 'stair_review' || layer.key === 'slab_hole',
    ).map((layer) => onWhite(layer.fill));
    expect(fills).toHaveLength(2);
    for (const call of calls) {
      if (call.kind === 'halo') {
        expect(call.color).toBe('#ffffff');
        expect(call.width).toBeGreaterThanOrEqual(3);
        continue;
      }
      for (const background of [[255, 255, 255], ...fills]) {
        expect(contrast(channels(call.color), background)).toBeGreaterThanOrEqual(4.5);
      }
    }
  });

  it('учитывает кольца проёма и косой контур при доле внутри зоны', () => {
    const element = (id: string, element_class: string, rings: number[][][]) => ({
      id,
      element_class,
      polygons_pt: [rings],
    });
    const zone = element('zone', 'stair_review', [
      [
        [0, 0],
        [10, 0],
        [10, 10],
        [0, 10],
      ],
    ]);
    // Треугольник: в зоне ровно половина площади и чуть меньше половины.
    const triangle = (id: string, shift: number) =>
      element(id, 'slab_hole', [
        [
          [shift, 0],
          [shift + 10, 0],
          [shift, 10],
        ],
      ]);
    // Кольцо вокруг зоны: охват пересекается, самой площади внутри нет.
    const ring = element('ring', 'slab_hole', [
      [
        [-5, -5],
        [15, -5],
        [15, 15],
        [-5, 15],
      ],
      [
        [0, 0],
        [10, 0],
        [10, 10],
        [0, 10],
      ],
    ]);
    const ids = stairHoleIds(
      [zone, triangle('half', 7), triangle('less', 7.2), ring],
      (el) => el.element_class === 'slab_hole',
    );
    expect([...ids]).toEqual(['half']);
  });

  it('показывает за сеткой только кандидатов вертикалей, без добавления вида в 3D', () => {
    const data = sampleMasks(0);
    const elements = [
      { origin: 'vertical', reason: 'outside_grid' },
      { origin: 'slab', reason: 'outside_grid' },
      { reason: 'outside_grid' },
      { origin: 'vertical', reason: 'small_component' },
    ].map((details, index) => ({
      id: String(index),
      element_class: 'review',
      polygons_pt: data.elements[1]?.polygons_pt ?? [],
      details: { ...details, view: '87.1' },
    }));
    const masks = { ...data, elements };
    expect(sheetViews(masks)).toEqual([]);
    expect(elements.filter((el) => reviewSteps[2]?.layers.includes(maskLayer(el)))).toEqual([
      elements[0],
    ]);
    expect(elements.filter((el) => reviewSteps[3]?.layers.includes(maskLayer(el)))).toEqual(
      elements.slice(1),
    );
    const paint = (visibleLayers = DEFAULT_MONOLITH_VISIBLE_LAYERS) => {
      const mock = mockContext();
      createMonolithPainter({ masks, visibleLayers }, { clear: true }).paint(
        mock.context,
        PLACEMENT,
        1,
        null,
      );
      return mock;
    };
    const shown = paint();
    expect(shown.stroke).toHaveBeenCalledOnce();
    expect(shown.setLineDash).toHaveBeenCalledWith([6, 3]);
    expect(
      paint({ ...DEFAULT_MONOLITH_VISIBLE_LAYERS, vertical_review: false }).stroke,
    ).not.toHaveBeenCalled();
    expect(
      paint({ ...DEFAULT_MONOLITH_VISIBLE_LAYERS, review: true }).stroke,
    ).toHaveBeenCalledTimes(4);
  });

  it('отделяет зоны маршей и неполные рамки от вычтенных проёмов', () => {
    const data = sampleMasks(0);
    const marks = ['symbol', 'partial', 'stairs'].map((opening_review) => ({
      id: opening_review,
      element_class: 'shaft_review',
      polygons_pt: data.elements[1]?.polygons_pt ?? [],
      details: { opening_review, accepted: false },
      area_m2: null,
    }));
    const masks = { ...data, elements: [...data.elements, ...marks] };
    const make = (visible: boolean) =>
      createMonolithPainter(
        { masks, visibleLayers: { ...DEFAULT_MONOLITH_VISIBLE_LAYERS, shaft_review: visible } },
        { clear: true },
      );
    const mock = mockContext();
    withMaskReview(make(true), { mode: 'differences', thin: false }).paint(
      mock.context,
      PLACEMENT,
      1,
      null,
    );
    expect(new Set(mock.fillStyles).size).toBe(3);
    expect(mock.setLineDash.mock.calls.filter(([dash]) => dash.length)).toHaveLength(2);
    expect(mock.setLineDash).toHaveBeenLastCalledWith([]);
    expect(make(false).hasDifferences).toBe(false);
  });

  it('рисует полигон с отверстиями через fill("evenodd") в порядке slab -> slab_hole -> column', () => {
    const mock = mockContext();
    const painter = createMonolithPainter(
      { masks: sampleMasks(0), visibleLayers: DEFAULT_MONOLITH_VISIBLE_LAYERS },
      { clear: true },
    );

    painter.paint(mock.context, PLACEMENT, 1, null);

    expect(mock.clearRect).toHaveBeenCalledTimes(1);
    expect(mock.fillCalls).toEqual(['evenodd', 'evenodd', 'evenodd']);
    expect(mock.strokeCalls).toBe(3);
    // Плита (2 кольца) + проём (1 кольцо) + колонна (1 кольцо) = 4 замкнутых кольца
    expect(mock.closePath).toHaveBeenCalledTimes(4);
    // Порядок цветов заливки: плиты (синий) -> проёмы (оранжевый) -> колонны (красный)
    expect(mock.fillStyles[0]).toContain('37, 99, 235');
    expect(mock.fillStyles[1]).toContain('234, 88, 12');
    expect(mock.fillStyles[2]).toContain('220, 38, 38');
  });

  it('учитывает фильтр видимости слоёв', () => {
    const mock = mockContext();
    const painter = createMonolithPainter(
      {
        masks: sampleMasks(0),
        visibleLayers: {
          ...DEFAULT_MONOLITH_VISIBLE_LAYERS,
          plan_roi: true,
          slab: false,
          slab_hole: false,
          wall: true,
          column: true,
          other: true,
        },
      },
      { clear: false },
    );

    painter.paint(mock.context, PLACEMENT, 1, null);

    expect(mock.clearRect).not.toHaveBeenCalled();
    expect(mock.fillCalls).toEqual(['evenodd']);
    expect(mock.strokeCalls).toBe(1);
    expect(mock.fillStyles[0]).toContain('220, 38, 38');
  });

  it('корректно отвечает на touches при пересечении и вне полосы', () => {
    const painter = createMonolithPainter(
      { masks: sampleMasks(0), visibleLayers: DEFAULT_MONOLITH_VISIBLE_LAYERS },
      { clear: true },
    );

    // Колонна находится в u=[0.2, 0.25], v=[0.2, 0.3] -> screen x=[260, 300], y=[130, 170]
    expect(painter.touches(PLACEMENT, 1, [{ x: 250, y: 120, width: 60, height: 60 }])).toBe(true);
    // Область далеко за пределами листа
    expect(painter.touches(PLACEMENT, 1, [{ x: 0, y: 0, width: 20, height: 20 }])).toBe(false);
  });

  it('рисует область плана plan_roi пунктиром без повторного поворота и учитывает её в touches', () => {
    const mock = mockContext();
    const masks: CadMonolithSheetMasksRead = {
      ...sampleMasks(90),
      elements: [],
      plan_regions_norm: [[0.1, 0.2, 0.6, 0.8]],
    };
    const painter = createMonolithPainter(
      { masks, visibleLayers: DEFAULT_MONOLITH_VISIBLE_LAYERS },
      { clear: true },
    );

    painter.paint(mock.context, PLACEMENT, 1, null);

    expect(mock.setLineDash).toHaveBeenCalledWith([6, 4]);
    expect(mock.setLineDash).toHaveBeenLastCalledWith([]);
    // x = 100 + 0.1*800 = 180, y = 50 + 0.2*400 = 130, w = 0.5*800 = 400, h = 0.6*400 = 240
    expect(mock.rect).toHaveBeenCalledTimes(1);
    const [rx, ry, rw, rh] = mock.rect.mock.calls[0] as [number, number, number, number];
    expect(rx).toBeCloseTo(180, 6);
    expect(ry).toBeCloseTo(130, 6);
    expect(rw).toBeCloseTo(400, 6);
    expect(rh).toBeCloseTo(240, 6);
    expect(mock.strokeCalls).toBe(1);
    expect(painter.touches(PLACEMENT, 1, [{ x: 200, y: 150, width: 40, height: 40 }])).toBe(true);
    expect(painter.touches(PLACEMENT, 1, [{ x: 0, y: 0, width: 20, height: 20 }])).toBe(false);
  });

  it('рисует координатную сетку осей (rotation_deg=0 и 90), сбрасывает пунктир и скрывает подписи на мелких превью', () => {
    const mock = mockContext();
    const masksRot0: CadMonolithSheetMasksRead = {
      ...sampleMasks(0),
      elements: [],
      window_pt: [100, 50, 900, 450],
      axes: {
        rotation_deg: 0,
        x_pt: { '1': 200, '2': 800 },
        y_pt: { А: 100, Б: 400 },
      },
    };
    const painter = createMonolithPainter(
      { masks: masksRot0, visibleLayers: DEFAULT_MONOLITH_VISIBLE_LAYERS },
      { clear: false },
    );

    painter.paint(mock.context, PLACEMENT, 1, null);

    expect(mock.setLineDash).toHaveBeenCalledWith([8, 4, 2, 4]);
    expect(mock.setLineDash).toHaveBeenLastCalledWith([]);
    // 4 оси -> 4 кружка и 4 подписи
    expect(mock.arc).toHaveBeenCalledTimes(4);
    expect(mock.fillText).toHaveBeenCalledTimes(4);
    expect(mock.fillText.mock.calls.map((c) => c[0])).toEqual(['1', '2', 'А', 'Б']);
    expect(painter.touches(PLACEMENT, 1, [{ x: 250, y: 120, width: 40, height: 40 }])).toBe(true);

    // При мелкой ширине (< 200 px) кружки и подписи не рисуются
    const smallMock = mockContext();
    painter.paint(smallMock.context, { ...PLACEMENT, width: 150, height: 75 }, 1, null);
    expect(smallMock.arc).not.toHaveBeenCalled();
    expect(smallMock.fillText).not.toHaveBeenCalled();

    // При rotation=90 и axes.rotation_deg=90 x_pt идёт вдоль MediaBox y (визуально вертикальная линия)
    const rot90Mock = mockContext();
    const masksRot90: CadMonolithSheetMasksRead = {
      ...sampleMasks(90),
      page_size_pt: [2000, 1000],
      elements: [],
      window_pt: [100, 200, 900, 1800],
      axes: {
        rotation_deg: 90,
        x_pt: { '1': 1000 },
        y_pt: { А: 500 },
      },
    };
    const rot90Painter = createMonolithPainter(
      { masks: masksRot90, visibleLayers: DEFAULT_MONOLITH_VISIBLE_LAYERS },
      { clear: false },
    );
    rot90Painter.paint(rot90Mock.context, PLACEMENT, 1, null);
    // Для оси '1' при y=1000, pageWidth=2000: u = (2000 - 1000)/2000 = 0.5 -> screen x = 100 + 0.5*800 = 500
    expect(rot90Mock.moveTo).toHaveBeenCalledWith(500, expect.any(Number));
    expect(rot90Mock.lineTo).toHaveBeenCalledWith(500, expect.any(Number));
    // Для оси 'А' при x=500, pageHeight=1000: v = 500/1000 = 0.5 -> screen y = 50 + 0.5*400 = 250
    expect(rot90Mock.moveTo).toHaveBeenCalledWith(expect.any(Number), 250);
    expect(rot90Mock.lineTo).toHaveBeenCalledWith(expect.any(Number), 250);
  });

  it('скрывает axes и plan_roi при отключении их в visibleLayers', () => {
    const mock = mockContext();
    const masks: CadMonolithSheetMasksRead = {
      ...sampleMasks(0),
      elements: [],
      plan_regions_norm: [[0.1, 0.1, 0.9, 0.9]],
      axes: { rotation_deg: 0, x_pt: { '1': 200 }, y_pt: { А: 100 } },
    };
    const painter = createMonolithPainter(
      {
        masks,
        visibleLayers: {
          ...DEFAULT_MONOLITH_VISIBLE_LAYERS,
          axes: false,
          plan_roi: false,
        },
      },
      { clear: false },
    );

    painter.paint(mock.context, PLACEMENT, 1, null);
    expect(mock.strokeCalls).toBe(0);
    expect(painter.touches(PLACEMENT, 1, [{ x: 100, y: 50, width: 800, height: 400 }])).toBe(false);
  });

  it('рисует рамки depth_groups при rotation=90 без повторного поворота и скрывает при depth_label=false', () => {
    const masks: CadMonolithSheetMasksRead = {
      ...sampleMasks(90),
      elements: [],
      depth_conflict: true,
      depth_groups: [
        {
          bounds_pt: [100, 50, 200, 100],
          thickness_mm: 200,
          owners: ['slab'],
          rows: [
            {
              top_mm: 9000,
              bounds_pt: [100, 120, 200, 150],
              labels: [[3, [40, 120, 90, 150]]],
            },
          ],
          nearby: [
            { top_mm: 9000, bounds_pt: [100, 120, 200, 150] },
            { top_mm: 12000, bounds_pt: [220, 120, 300, 150] },
          ],
        },
      ],
    };

    const hidden = createMonolithPainter(
      { masks, visibleLayers: { ...DEFAULT_MONOLITH_VISIBLE_LAYERS, depth_label: false } },
      { clear: false },
    );
    const hiddenMock = mockContext();
    hidden.paint(hiddenMock.context, PLACEMENT, 1, null);
    expect(hiddenMock.strokeCalls).toBe(0);
    expect(hidden.touches(PLACEMENT, 1, [{ x: 100, y: 50, width: 800, height: 400 }])).toBe(false);

    const visible = createMonolithPainter(
      { masks, visibleLayers: { ...DEFAULT_MONOLITH_VISIBLE_LAYERS, depth_label: true } },
      { clear: false },
    );
    const mock = mockContext();
    visible.paint(mock.context, PLACEMENT, 1, null);
    // group.bounds_pt + row.bounds_pt + row.labels[0] + 1 уникальный nearby = 4 прямоугольника
    expect(mock.rect).toHaveBeenCalledTimes(4);
    const [gx, gy, gw, gh] = mock.rect.mock.calls[0] as [number, number, number, number];
    // [100/1000, 50/500, 200/1000, 100/500] -> [0.1, 0.1, 0.2, 0.2] на PLACEMENT(100, 50, 800, 400)
    expect(gx).toBeCloseTo(180, 6);
    expect(gy).toBeCloseTo(90, 6);
    expect(gw).toBeCloseTo(80, 6);
    expect(gh).toBeCloseTo(40, 6);
    expect(mock.setLineDash).toHaveBeenCalledWith([4, 3]);
    expect(mock.setLineDash).toHaveBeenLastCalledWith([]);
    expect(mock.fillText.mock.calls.map((c) => c[0])).toEqual(['№1 · t=200']);
    expect(visible.touches(PLACEMENT, 1, [{ x: 185, y: 95, width: 20, height: 20 }])).toBe(true);
    // Учитываем левую границу номера этажа и весь столбец, не перекрываем исходную отметку.
    expect(mock.fillText).toHaveBeenCalledWith('№1 · t=200', 132, 87);
    expect(visible.touches(PLACEMENT, 1, [{ x: 145, y: 78, width: 10, height: 6 }])).toBe(true);
    expect(visible.touches(PLACEMENT, 1, [{ x: 750, y: 350, width: 40, height: 40 }])).toBe(false);
  });

  it('оставляет отметку над толщиной видимой даже у верхней границы PDF', () => {
    for (const top of [0, 60]) {
      const masks: CadMonolithSheetMasksRead = {
        ...sampleMasks(0),
        elements: [],
        depth_groups: [
          {
            bounds_pt: [100, 100, 200, 125],
            thickness_mm: 300,
            owners: [],
            rows: [],
            nearby: [{ top_mm: -100, bounds_pt: [100, top, 200, 99] }],
          },
        ],
      };
      const painter = createMonolithPainter(
        { masks, visibleLayers: { ...DEFAULT_MONOLITH_VISIBLE_LAYERS, depth_label: true } },
        { clear: false },
      );
      const mock = mockContext();
      painter.paint(mock.context, PLACEMENT, 1, null);
      expect(mock.fillText).toHaveBeenCalledWith('№1 · t=300', 180, top === 0 ? 165 : 95);
    }
  });
});
