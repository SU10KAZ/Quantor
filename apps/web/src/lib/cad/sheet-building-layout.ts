import type { Point2 } from './building3d-geometry';
import type { ISheetSlab, ISheetStorey, ISheetVolume } from './sheet-building';

type Parts = ISheetSlab['parts'];
type Body = { readonly parts: Parts };

interface IBox {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

const GAP_M = 10;
const emptyBox = (): IBox => ({ x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity });

const include = (box: IBox, other: IBox): void => {
  box.x0 = Math.min(box.x0, other.x0);
  box.y0 = Math.min(box.y0, other.y0);
  box.x1 = Math.max(box.x1, other.x1);
  box.y1 = Math.max(box.y1, other.y1);
};

// У типовых этажей общие контуры плит и целые массивы вертикалей.
const partBoxes = new WeakMap<Parts, IBox>();
const bodyBoxes = new WeakMap<readonly Body[], IBox>();

const bounds = (bodies: readonly Body[]): IBox => {
  const known = bodyBoxes.get(bodies);
  if (known) return known;
  const box = emptyBox();
  for (const { parts } of bodies) {
    let part = partBoxes.get(parts);
    if (!part) {
      part = emptyBox();
      for (const [shell = []] of parts)
        for (const [x, y] of shell) {
          part.x0 = Math.min(part.x0, x);
          part.y0 = Math.min(part.y0, y);
          part.x1 = Math.max(part.x1, x);
          part.y1 = Math.max(part.y1, y);
        }
      partBoxes.set(parts, part);
    }
    include(box, part);
  }
  bodyBoxes.set(bodies, box);
  return box;
};

// Планировщик узнаёт этаж по ссылке. Храним только последний сдвиг каждого исходного объекта.
const memoShift = <T extends object>(move: (value: T, dx: number, dy: number) => T) => {
  const cache = new WeakMap<T, { dx: number; dy: number; result: T }>();
  return (value: T, dx: number, dy: number): T => {
    if (dx === 0 && dy === 0) return value;
    const known = cache.get(value);
    if (known && known.dx === dx && known.dy === dy) return known.result;
    const result = move(value, dx, dy);
    cache.set(value, { dx, dy, result });
    return result;
  };
};

const shiftParts = memoShift<Parts>((parts, dx, dy) =>
  parts.map((part) => part.map((ring) => ring.map(([x, y]): Point2 => [x + dx, y + dy]))),
);

const shiftBodies = <T extends Body>(bodies: readonly T[], dx: number, dy: number): T[] =>
  bodies.map((body) => ({ ...body, parts: shiftParts(body.parts, dx, dy) }));

const shiftVerticals = memoShift<ISheetStorey['verticals']>(shiftBodies);
const shiftStorey = memoShift<ISheetStorey>((storey, dx, dy) => ({
  ...storey,
  slabs: shiftBodies(storey.slabs, dx, dy),
  verticals: shiftVerticals(storey.verticals, dx, dy),
  beams: shiftBodies(storey.beams, dx, dy),
}));

/** Только для просмотра. Координаты разных выпусков и локальные оси томов независимы. */
export function layoutSheetBuilding(
  volumes: readonly ISheetVolume[],
  release: string | null,
): { storeys: ISheetStorey[]; detached: ReadonlyMap<string, string> } {
  const storeys: ISheetStorey[] = [];
  const detached = new Map<string, string>();
  const groups = new Map<string, { box: IBox; indices: number[] }>();
  const main = emptyBox();
  const names = new Map<string, Set<string>>();
  for (const { storeys: floors, gridReleaseId, previews = [] } of volumes) {
    const grid = gridReleaseId?.trim() ? gridReleaseId : null;
    for (const storey of [...floors, ...previews]) {
      const index = storeys.push(storey) - 1;
      const preview = storey.previewOf;
      const local = !!preview || storey.frame === 'volume';
      let box = main;
      if (local || !grid || grid !== release) {
        const key = preview
          ? `preview:${storey.revisionId}:${preview}`
          : local
            ? `volume:${storey.revisionId}`
            : grid
              ? `grid:${grid}`
              : `unknown:${storey.revisionId}`;
        let group = groups.get(key);
        if (!group) {
          group = { box: emptyBox(), indices: [] };
          groups.set(key, group);
        }
        group.indices.push(index);
        if (previews.length && local) {
          const label = storey.title?.match(
            /корпус\s*№?\s*\d+(?:[./-]\d+)*[а-яa-z]?(?![\dа-яa-z])/i,
          )?.[0];
          if (label) {
            const found = names.get(key) ?? new Set<string>();
            found.add(label);
            names.set(key, found);
          }
        }
        box = group.box;
        detached.set(
          storey.key,
          preview
            ? `Отдельно · оси листа ${preview}`
            : local
              ? 'Отдельно · оси тома'
              : 'Отдельно · другая сетка',
        );
      }
      include(box, bounds(storey.slabs));
      include(box, bounds(storey.verticals));
      include(box, bounds(storey.beams));
    }
  }

  for (const [key, labels] of names) {
    if (labels.size !== 1) continue;
    for (const index of groups.get(key)!.indices) {
      const item = storeys[index]!;
      detached.set(item.key, `${[...labels][0]} · ${detached.get(item.key)}`);
    }
  }

  // Один том в одной системе координат можно показывать как есть.
  const anchored = Number.isFinite(main.x0);
  if (!anchored && volumes.length === 1 && groups.size === 1) return { storeys, detached };

  // Набираем ряды примерно в квадрат. Без основной сетки начинаем у нуля сцены.
  const area = (box: IBox) => (box.x1 - box.x0 + GAP_M) * (box.y1 - box.y0 + GAP_M);
  let total = anchored ? area(main) : 0;
  for (const { box } of groups.values()) if (Number.isFinite(box.x0)) total += area(box);
  const left = anchored ? main.x0 : 0;
  const right = left + Math.sqrt(total);
  let x = anchored ? main.x1 + GAP_M : left;
  let y = anchored ? main.y0 : 0;
  let rowEnd = anchored ? main.y1 : y;
  for (const { box, indices } of groups.values()) {
    if (!Number.isFinite(box.x0)) continue;
    const width = box.x1 - box.x0;
    if (x > left && x + width > right && groups.size > 1) {
      x = left;
      y = rowEnd + GAP_M;
    }
    const dx = x - box.x0;
    const dy = y - box.y0;
    for (const index of indices) storeys[index] = shiftStorey(storeys[index]!, dx, dy);
    x += width + GAP_M;
    rowEnd = Math.max(rowEnd, y + (box.y1 - box.y0));
  }
  return { storeys, detached };
}
