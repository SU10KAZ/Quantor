import { describe, expect, it } from 'vitest';

import { construction } from './constructions-fixtures';
import { buildShapes } from './constructions';
import { createConstructionsPainter, type IConstructionPaintData } from './constructions-painter';

const COLORS = {
  masonry: 'brown',
  monolith: 'indigo',
  monolithLine: 'indigo',
  monolithHalo: 'white',
  slab: 'teal',
  check: 'amber',
  accent: 'blue',
  notInVor: 'red',
};
const FRAME = { originX: 100, originY: 500, mmPerPt: 10 };
const PAGE = { width: 1000, height: 1000 };
const PLACEMENT = { x: 0, y: 0, width: 1000, height: 1000, rotation: 0 as const };

const recording = () => {
  const calls: {
    name: string;
    args: unknown[];
    fill: unknown;
    stroke: unknown;
    alpha: number;
    width: number;
  }[] = [];
  const state = { fill: '', stroke: '', alpha: 1, width: 1 };
  const context = new Proxy(
    { canvas: { width: 1000, height: 1000 } },
    {
      get: (target, key) => {
        if (key in target) return Reflect.get(target, key);
        return (...args: unknown[]) =>
          void calls.push({
            name: String(key),
            args,
            fill: state.fill,
            stroke: state.stroke,
            alpha: state.alpha,
            width: state.width,
          });
      },
      set: (_target, key, value) => {
        if (key === 'fillStyle') state.fill = value;
        if (key === 'strokeStyle') state.stroke = value;
        if (key === 'globalAlpha') state.alpha = value;
        if (key === 'lineWidth') state.width = value;
        return true;
      },
    },
  ) as unknown as CanvasRenderingContext2D;
  return { context, calls };
};

const data = (selected: string[] = [], showAll = true): IConstructionPaintData => ({
  shapes: buildShapes(
    [
      construction({ id: 'm' }),
      construction({ id: 'c', kind: 'monolith_wall' }),
      construction({
        id: 'k',
        computed: { ...construction({ id: 'x' }).computed, status: 'thickness_check' },
      }),
      construction({ id: 'acc', accepted: true }),
    ],
    FRAME,
    PAGE,
  ),
  colors: COLORS,
  selected: new Set(selected),
  showAll,
});

describe('рисовальщик конструкций', () => {
  it('кладка, монолит и «проверить» - разные токены заливки, заливка evenodd', () => {
    const { context, calls } = recording();
    createConstructionsPainter(data(), { clear: true }).paint(context, PLACEMENT, 1, null);
    const fills = calls.filter((call) => call.name === 'fill');
    expect(new Set(fills.map((call) => call.fill))).toEqual(new Set(['brown', 'indigo', 'amber']));
    expect(fills.every((call) => call.args[0] === 'evenodd')).toBe(true);
  });

  it('контур монолита - свой токен поверх ореола, у прочих - цвет заливки', () => {
    const { context, calls } = recording();
    const painter = createConstructionsPainter(
      { ...data(), colors: { ...COLORS, monolithLine: 'navy' } },
      { clear: true },
    );
    painter.paint(context, PLACEMENT, 1, null);
    const strokes = calls.filter((call) => call.name === 'stroke');
    const of = (fill: string) =>
      strokes.filter((call) => call.fill === fill).map(({ stroke }) => stroke);
    expect(of('indigo')).toEqual(['white', 'navy']);
    expect(new Set(of('brown'))).toEqual(new Set(['brown']));
  });

  it('принятая заливка плотнее, выделенная - контур акцента потолще', () => {
    const { context, calls } = recording();
    createConstructionsPainter(data(['m']), { clear: true }).paint(context, PLACEMENT, 1, null);
    const fills = calls.filter((call) => call.name === 'fill');
    const plain = fills.find((call) => call.fill === 'indigo');
    const accepted = fills.filter((call) => call.fill === 'brown').map((call) => call.alpha);
    expect(Math.max(...accepted)).toBeGreaterThan(plain?.alpha ?? 1);
    const strokes = calls.filter((call) => call.name === 'stroke');
    const selectedStroke = strokes.find((call) => call.stroke === 'blue');
    expect(selectedStroke).toBeDefined();
    expect(selectedStroke?.width).toBeGreaterThan(
      Math.max(...strokes.filter((c) => c.stroke !== 'blue').map((c) => c.width)),
    );
    // Выделенная рисуется последней.
    expect(calls.filter((call) => call.name === 'stroke').at(-1)?.stroke).toBe('blue');
  });

  it('поверх чужого слоя (clear: false) холст не очищается', () => {
    const over = recording();
    createConstructionsPainter(data(), { clear: false }).paint(over.context, PLACEMENT, 1, null);
    expect(over.calls.some((call) => call.name === 'clearRect')).toBe(false);
    const alone = recording();
    createConstructionsPainter(data(), { clear: true }).paint(alone.context, PLACEMENT, 1, null);
    expect(alone.calls.some((call) => call.name === 'clearRect')).toBe(true);
  });

  it('вне полосы ничего не рисуется; touches согласован с paint', () => {
    const painter = createConstructionsPainter(data(), { clear: true });
    const strip = [{ x: 0, y: 800, width: 1000, height: 200 }];
    const { context, calls } = recording();
    painter.paint(context, PLACEMENT, 1, strip);
    expect(calls.some((call) => call.name === 'fill')).toBe(false);
    expect(painter.touches(PLACEMENT, 1, strip)).toBe(false);
    expect(painter.touches(PLACEMENT, 1, [{ x: 100, y: 480, width: 100, height: 40 }])).toBe(true);
  });
});

describe('плита перекрытия', () => {
  const slab = construction({
    id: 's',
    kind: 'floor_slab',
    polygon: {
      shell: [
        [0, 0],
        [6000, 0],
        [6000, 4000],
        [0, 4000],
      ],
      holes: [
        [
          [2500, 2500],
          [3500, 2500],
          [3500, 3500],
          [2500, 3500],
        ],
      ],
    },
  });
  const slabData = (selected: string[] = [], showAll = true): IConstructionPaintData => ({
    ...data(selected, showAll),
    // Плита стоит в списке последней, как у сервера: рисоваться она должна первой.
    shapes: buildShapes([construction({ id: 'm' }), slab], FRAME, PAGE),
  });

  it('рисуется первой, своим токеном, слабее стен; отверстие - вырезом evenodd', () => {
    const { context, calls } = recording();
    createConstructionsPainter(slabData(), { clear: true }).paint(context, PLACEMENT, 1, null);
    const fills = calls.filter((call) => call.name === 'fill');
    expect(fills.map((call) => call.fill)).toEqual(['teal', 'brown']);
    expect(fills[0]?.args[0]).toBe('evenodd');
    expect(fills[0]?.alpha).toBeLessThan(fills[1]?.alpha ?? 0);
    // Контур плиты: внешнее кольцо и отверстие - два замкнутых подпути.
    const firstFill = calls.findIndex((call) => call.name === 'fill');
    expect(calls.slice(0, firstFill).filter((call) => call.name === 'closePath')).toHaveLength(2);
  });

  it('выбранная плита - подсветка как у стены, но под выбранной стеной', () => {
    const { context, calls } = recording();
    createConstructionsPainter(slabData(['s', 'm']), { clear: true }).paint(
      context,
      PLACEMENT,
      1,
      null,
    );
    const fills = calls.filter((call) => call.name === 'fill');
    expect(fills.map((call) => call.fill)).toEqual(['teal', 'brown']);
    expect(fills.map((call) => call.alpha)).toEqual([0.45, 0.75]);
    const strokes = calls.filter((call) => call.name === 'stroke');
    expect(strokes.map((call) => call.stroke)).toEqual(['blue', 'blue']);
    expect(strokes[0]?.width).toBeGreaterThan(1.5);
  });

  it('при showAll = false рисуется только выбранная плита', () => {
    const { context, calls } = recording();
    createConstructionsPainter(slabData(['s'], false), { clear: true }).paint(
      context,
      PLACEMENT,
      1,
      null,
    );
    expect(calls.filter((call) => call.name === 'fill').map((call) => call.fill)).toEqual(['teal']);
  });
});

describe('показ только выбранных (showAll = false)', () => {
  it('невыбранные не рисуются: без выбора нет ни заливки, ни обводки, touches ложен', () => {
    const { context, calls } = recording();
    const painter = createConstructionsPainter(data([], false), { clear: true });
    painter.paint(context, PLACEMENT, 1, null);
    expect(calls.some((call) => call.name === 'fill' || call.name === 'stroke')).toBe(false);
    expect(painter.touches(PLACEMENT, 1, [{ x: 0, y: 0, width: 1000, height: 1000 }])).toBe(false);
  });

  it('выбранная рисуется со стилем выбора, остальные - нет', () => {
    const { context, calls } = recording();
    const painter = createConstructionsPainter(data(['m'], false), { clear: true });
    painter.paint(context, PLACEMENT, 1, null);
    const fills = calls.filter((call) => call.name === 'fill');
    expect(fills).toHaveLength(1);
    expect(fills[0]?.fill).toBe('brown');
    expect(fills[0]?.alpha).toBe(0.75);
    const strokes = calls.filter((call) => call.name === 'stroke');
    expect(strokes).toHaveLength(1);
    expect(strokes[0]?.stroke).toBe('blue');
    expect(painter.touches(PLACEMENT, 1, [{ x: 100, y: 480, width: 100, height: 40 }])).toBe(true);
  });

  it('«не в ВОР» при showAll = false не рисуется даже у выбранной', () => {
    const { context, calls } = recording();
    createConstructionsPainter(
      { ...data(['m'], false), notInVor: new Set(['m']) },
      { clear: true },
    ).paint(context, PLACEMENT, 1, null);
    expect(calls.some((call) => call.stroke === 'red')).toBe(false);
    expect(calls.some((call) => call.name === 'clip')).toBe(false);
  });
});

describe('подсветка «не в ВОР»', () => {
  const hatched = (notInVor: ReadonlySet<string> | undefined) => {
    const { context, calls } = recording();
    createConstructionsPainter({ ...data(), notInVor }, { clear: true }).paint(
      context,
      PLACEMENT,
      1,
      null,
    );
    return calls.filter((call) => call.stroke === 'red' && call.name === 'stroke');
  };

  it('без набора (ВОР не загружен или подсветка выключена) токен «не в ВОР» не используется', () => {
    expect(hatched(undefined)).toHaveLength(0);
    expect(hatched(new Set())).toHaveLength(0);
  });

  it('конструкция из набора: штриховка и пунктирный контур токеном, остальные без них', () => {
    const { context, calls } = recording();
    createConstructionsPainter({ ...data(), notInVor: new Set(['m']) }, { clear: true }).paint(
      context,
      PLACEMENT,
      1,
      null,
    );
    const strokes = calls.filter((call) => call.stroke === 'red' && call.name === 'stroke');
    // Штриховка и контур - по одной конструкции 'm'.
    expect(strokes).toHaveLength(2);
    expect(calls.some((call) => call.name === 'clip')).toBe(true);
    expect(
      calls
        .filter((call) => call.name === 'setLineDash')
        .some((call) => (call.args[0] as number[]).length > 0),
    ).toBe(true);
  });
});
