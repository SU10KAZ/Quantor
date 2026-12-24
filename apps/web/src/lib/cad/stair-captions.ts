import type { CadMonolithMaskElementRead as Element } from '@quantor/api-client';

export const STAIR_ZONE_CAPTION = 'Лестница · на проверку';
export const STAIR_HOLE_CAPTION = 'Вероятно, лестница';

/**
 * Тёмный текст с белой обводкой читается и на белом листе, и на заливке слоя.
 * Лист чертежа всегда белый, поэтому от темы цвета не зависят.
 */
export const STAIR_CAPTION_COLOR = '#111827';
export const STAIR_CAPTION_HALO = '#ffffff';

/** Подпись лестницы: одинаково на листе и в предпросмотре. Базовую линию задаёт вызывающий. */
export const drawStairCaption = (
  context: CanvasRenderingContext2D,
  text: string,
  x: number,
  y: number,
): void => {
  const { lineJoin, lineWidth } = context;
  context.font = '600 10px sans-serif';
  context.textAlign = 'center';
  context.lineJoin = 'round';
  context.lineWidth = 3;
  context.strokeStyle = STAIR_CAPTION_HALO;
  context.strokeText(text, x, y);
  context.fillStyle = STAIR_CAPTION_COLOR;
  context.fillText(text, x, y);
  context.lineJoin = lineJoin;
  context.lineWidth = lineWidth;
};

/**
 * Доля площади проёма внутри зоны, с которой он считается вырезом лестницы. Зона охватывает
 * только ступени, поэтому мерить долю зоны нельзя. На пробном комплекте КР у 13 подписанных
 * проёмов доля 0,79–0,98, у остальных задетых — не больше 0,13. Среди них вырез
 * между маршами, зона которого лежит на других ступенях: он остаётся без подписи.
 */
export const STAIR_HOLE_SHARE = 0.5;

type Bounds = readonly [number, number, number, number];
type Point = readonly [number, number];

const ringArea = (ring: readonly Point[]): number =>
  Math.abs(
    ring.reduce((sum, [x, y], i) => {
      const [u, v] = ring[(i + 1) % ring.length] ?? [x, y];
      return sum + x * v - u * y;
    }, 0),
  ) / 2;

/** Отсечение кольца прямоугольником (Сазерленд — Ходжман), по одной стороне за проход. */
const clipRing = (ring: readonly Point[], [left, top, right, bottom]: Bounds): readonly Point[] => {
  const sides = [
    [0, left, 1],
    [0, right, -1],
    [1, top, 1],
    [1, bottom, -1],
  ] as const;
  return sides.reduce<readonly Point[]>(
    (points, [axis, limit, sign]) =>
      points.flatMap((to, i) => {
        const from = points[(i + points.length - 1) % points.length] ?? to;
        const a = (from[axis] - limit) * sign;
        const b = (to[axis] - limit) * sign;
        const cross: Point[] =
          a < 0 !== b < 0
            ? [
                [
                  from[0] + ((to[0] - from[0]) * a) / (a - b),
                  from[1] + ((to[1] - from[1]) * a) / (a - b),
                ],
              ]
            : [];
        return b < 0 ? cross : [...cross, to];
      }),
    ring,
  );
};

const polygons = (element: Element): readonly (readonly (readonly Point[])[])[] =>
  element.polygons_pt.map((polygon) =>
    polygon.map((ring) => ring.map(([x = 0, y = 0]): Point => [x, y])),
  );

/** Площадь элемента: внешнее кольцо минус внутренние, при необходимости внутри рамки. */
const area = (element: Element, clip?: Bounds): number =>
  polygons(element).reduce(
    (total, rings) =>
      total +
      rings.reduce((sum, ring, i) => {
        const part = ringArea(clip ? clipRing(ring, clip) : ring);
        return i === 0 ? sum + part : sum - part;
      }, 0),
    0,
  );

const boundsOf = (element: Element): Bounds => {
  const points = polygons(element).flatMap((rings) => rings[0] ?? []);
  const xs = points.map(([x]) => x);
  const ys = points.map(([, y]) => y);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
};

/**
 * Проёмы плиты, большей частью лежащие в зоне лестницы того же вида. Только подпись на листе:
 * класс, контур, вычет и объём проёма не меняются.
 */
export const stairHoleIds = (
  elements: readonly Element[],
  isHole: (element: Element) => boolean,
): ReadonlySet<string> => {
  const zones = elements
    .filter((el) => el.element_class === 'stair_review')
    .map((el) => ({ roi: el.details?.roi, bounds: boundsOf(el) }));
  if (zones.length === 0) return new Set();
  return new Set(
    elements
      .filter((el) => {
        if (!isHole(el)) return false;
        const whole = area(el);
        return zones.some(
          (zone) =>
            zone.roi === el.details?.roi &&
            whole > 0 &&
            area(el, zone.bounds) >= whole * STAIR_HOLE_SHARE,
        );
      })
      .map((el) => el.id),
  );
};
