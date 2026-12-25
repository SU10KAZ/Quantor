import { describe, expect, it } from 'vitest';

import { roofArea } from '@/components/cad/roof/roof-fixtures';

import { buildRoofShapes, createRoofPainter, type IRoofPaintData } from './roof-painter';

const COLORS = { accepted: 'green', excluded: 'grey', unreviewed: 'amber', accent: 'blue' };
const FRAME = { originX: 100, originY: 500, mmPerPt: 10 };
const PAGE = { width: 1000, height: 1000 };
const PLACEMENT = { x: 0, y: 0, width: 1000, height: 1000, rotation: 0 as const };

const recording = () => {
  const calls: { name: string; args: unknown[]; fill: unknown; stroke: unknown; width: number }[] =
    [];
  const state = { fill: '', stroke: '', width: 1 };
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
            width: state.width,
          });
      },
      set: (_target, key, value) => {
        if (key === 'fillStyle') state.fill = value;
        if (key === 'strokeStyle') state.stroke = value;
        if (key === 'lineWidth') state.width = value;
        return true;
      },
    },
  ) as unknown as CanvasRenderingContext2D;
  return { context, calls };
};

const HOLE: [number, number][] = [
  [200, 200],
  [800, 200],
  [800, 800],
  [200, 800],
];

const data = (activeId: string | null = null): IRoofPaintData => ({
  shapes: buildRoofShapes(
    [
      roofArea({ id: 'new', holes: [HOLE] }),
      roofArea({ id: 'yes', decision: 'accepted' }),
      roofArea({ id: 'no', decision: 'excluded' }),
    ],
    FRAME,
    PAGE,
  ),
  colors: COLORS,
  activeId,
});

const paint = (input: IRoofPaintData, clear = true) => {
  const { context, calls } = recording();
  createRoofPainter(input, { clear }).paint(context, PLACEMENT, 1, null);
  return calls;
};

describe('рисовальщик кровли', () => {
  it('переводит мм вида в координаты листа тем же кадром, что конструкции', () => {
    const [shape] = data().shapes;
    // 1000 мм = 100 pt вправо и вверх от начала (100; 500) на листе 1000 pt.
    expect(shape?.rings[0]?.[2]).toEqual({ x: 0.2, y: 0.4 });
  });

  it('цвет по решению, заливка evenodd: отверстие не заливается', () => {
    const calls = paint(data());
    const fills = calls.filter((call) => call.name === 'fill');
    expect(fills.map((call) => call.fill)).toEqual(['amber', 'green', 'grey']);
    expect(fills.every((call) => call.args[0] === 'evenodd')).toBe(true);
    // У участка с отверстием два замкнутых кольца в одном пути.
    const first = calls.slice(0, calls.indexOf(fills[0]!));
    expect(first.filter((call) => call.name === 'closePath')).toHaveLength(2);
  });

  it('исключённый - пунктиром, выбранный - контуром акцента последним', () => {
    const calls = paint(data('new'));
    const dashes = calls.filter((call) => call.name === 'setLineDash').map((call) => call.args[0]);
    expect(dashes).toContainEqual([5, 4]);
    const strokes = calls.filter((call) => call.name === 'stroke');
    expect(strokes.at(-1)).toMatchObject({ stroke: 'blue', width: 3 });
    expect(strokes.slice(0, -1).every((call) => call.stroke !== 'blue')).toBe(true);
  });

  it('чистит холст только без других рисовальщиков; вне охвата ничего не рисует', () => {
    expect(paint(data()).some((call) => call.name === 'clearRect')).toBe(true);
    expect(paint(data(), false).some((call) => call.name === 'clearRect')).toBe(false);
    const painter = createRoofPainter(data(), { clear: true });
    expect(painter.touches(PLACEMENT, 1, [{ x: 100, y: 400, width: 10, height: 10 }])).toBe(true);
    expect(painter.touches(PLACEMENT, 1, [{ x: 900, y: 900, width: 10, height: 10 }])).toBe(false);
  });
});
