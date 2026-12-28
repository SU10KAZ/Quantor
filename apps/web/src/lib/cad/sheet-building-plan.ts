import type { Point2 } from './building3d-geometry';
import { floorTone } from './building-viewer-colors';
import type {
  HiddenPart,
  IViewerGroupLabel,
  IViewerLevel,
  SceneFloor,
  ScenePlan,
} from './building-viewer-geometry';
import type { ISheetStorey, SheetSlabKind } from './sheet-building';

/**
 * Черновик здания по маскам КР для просмотрщика объекта: этаж вида - этаж сцены, плиты - участки со
 * своей толщиной, вертикали - со своей высотой. Начало координат сцены - начало сетки и нулевая отметка:
 * пришедший позже том не сдвигает уже построенные. Выключенное скрывается, а не разбирается; заново
 * строятся только этажи, через которые проходит срез.
 */

export type SheetKind = SheetSlabKind | 'vertical';

export interface ISheetFilter {
  /** Включённые тома. */
  readonly volumes: ReadonlySet<string>;
  readonly kinds: ReadonlySet<SheetKind>;
  /** Номер этажа из заголовка вида; `undefined` - все этажи, `null` - этажи без номера. */
  readonly floor?: number | null;
  /** Срез: выше этой отметки, мм, ничего нет; `null` - без среза. */
  readonly cutMm: number | null;
}

interface IBox {
  readonly x0: number;
  readonly x1: number;
  readonly y0: number;
  readonly y1: number;
}

const LABEL_LIFT_M = 2;
const metres = (mm: number): number => mm / 1000;

/** Тело не выше среза; целиком над срезом - `null`. Срезанная призма сверху закрыта. */
const cutLevel = (level: IViewerLevel, cut: number): IViewerLevel | null => {
  if (level.top <= cut) return level;
  const depth = (level.depth ?? 0) - (level.top - cut);
  return depth > 0 ? { ...level, top: cut, depth } : null;
};

const buildSpec = (
  storey: ISheetStorey,
  slabKinds: ReadonlySet<SheetKind> | null,
  cutMm: number | null,
): SceneFloor | null => {
  const cut = cutMm === null ? Infinity : metres(cutMm);
  const body = (parts: ISheetStorey['slabs'][number]['parts'], top: number, depth: number) =>
    parts.flatMap(([shell = [], ...holes]) => cutLevel({ shell, holes, top, depth }, cut) ?? []);
  const slabTop = metres(storey.topMm);
  const levels = storey.slabs
    .filter((slab) => slabKinds === null || slabKinds.has(slab.kind))
    .flatMap((slab) => body(slab.parts, metres(slab.topMm), metres(slab.thicknessMm)));
  const maskVerticals = storey.verticals.flatMap((item) =>
    body(item.parts, slabTop + metres(item.heightMm), metres(item.heightMm)),
  );
  if (!levels.length && !maskVerticals.length) return null;
  const wallTop = maskVerticals.reduce((top, item) => Math.max(top, item.top), slabTop);
  return {
    key: storey.key,
    tone: floorTone(null, storey.topMm),
    floor: { base_z_mm: storey.topMm },
    slabTop,
    slabBottom: levels.reduce((low, item) => Math.min(low, item.top - (item.depth ?? 0)), slabTop),
    wallTop,
    volumeTop: levels.reduce((top, item) => Math.max(top, item.top), wallTop),
    levels,
    maskVerticals,
    hideSlab: !levels.length,
    shell: [],
    walls: [],
    windows: [],
  };
};

/** Низ и верх тел этажа, мм: границы ползунка среза. */
export const storeyRange = (storey: ISheetStorey): readonly [number, number] => [
  storey.slabs.reduce((low, slab) => Math.min(low, slab.topMm - slab.thicknessMm), storey.topMm),
  storey.verticals.reduce((top, item) => Math.max(top, storey.topMm + item.heightMm), storey.topMm),
];

const union = (boxes: readonly IBox[]): IBox => ({
  x0: boxes.reduce((value, box) => Math.min(value, box.x0), Infinity),
  x1: boxes.reduce((value, box) => Math.max(value, box.x1), -Infinity),
  y0: boxes.reduce((value, box) => Math.min(value, box.y0), Infinity),
  y1: boxes.reduce((value, box) => Math.max(value, box.y1), -Infinity),
});

const boxOf = (storey: ISheetStorey): IBox => {
  let [x0, x1, y0, y1] = [Infinity, -Infinity, Infinity, -Infinity];
  for (const { parts } of [...storey.slabs, ...storey.verticals])
    for (const [shell = []] of parts)
      for (const [x, y] of shell) {
        x0 = Math.min(x0, x);
        x1 = Math.max(x1, x);
        y0 = Math.min(y0, y);
        y1 = Math.max(y1, y);
      }
  return { x0, x1, y0, y1 };
};

/** Что скрыть у этажа; `null` - видно всё. Плиты и фундаменты этажа лежат в одном меше. */
const hiddenPart = (storey: ISheetStorey, filter: ISheetFilter): HiddenPart | null => {
  const other = filter.floor !== undefined && storey.floor !== filter.floor;
  if (other || !filter.volumes.has(storey.revisionId)) return 'all';
  if (filter.cutMm !== null && storeyRange(storey)[0] >= filter.cutMm) return 'all';
  const slabs = storey.slabs.some((slab) => filter.kinds.has(slab.kind));
  const verticals = storey.verticals.length > 0 && filter.kinds.has('vertical');
  if (slabs) return verticals || !storey.verticals.length ? null : 'verticals';
  return verticals ? 'slabs' : 'all';
};

/** Построитель плана с памятью: этаж, которого срез не касается, отдаётся сцене тем же объектом. */
export const createSheetPlanner = () => {
  const specs = new WeakMap<ISheetStorey, { key: string; spec: SceneFloor | null }>();
  const boxes = new WeakMap<ISheetStorey, IBox>();
  const specOf = (storey: ISheetStorey, filter: ISheetFilter): SceneFloor | null => {
    const [low, high] = storeyRange(storey);
    const cut = filter.cutMm !== null && low < filter.cutMm && filter.cutMm < high;
    // Фундамент и плиту одного этажа по отдельности иначе не выключить: меш у них общий.
    const on = new Set(storey.slabs.map((slab) => slab.kind).filter((k) => filter.kinds.has(k)));
    const mixed = on.size > 0 && storey.slabs.some((slab) => !on.has(slab.kind));
    const key = `${cut ? filter.cutMm : ''}|${mixed ? [...on].join() : ''}`;
    const known = specs.get(storey);
    if (known?.key === key) return known.spec;
    const spec = buildSpec(storey, mixed ? on : null, cut ? filter.cutMm : null);
    specs.set(storey, { key, spec });
    return spec;
  };
  return (
    storeys: readonly ISheetStorey[],
    filter: ISheetFilter,
    /** Подпись тома над его верхним видимым этажом. */
    nameOf: (revisionId: string) => string,
  ): ScenePlan | null => {
    const floors: SceneFloor[] = [];
    const hidden = new Map<string, HiddenPart>();
    const shown = new Map<string, { spec: SceneFloor; box: IBox }[]>();
    for (const storey of storeys) {
      const spec = specOf(storey, filter);
      if (!spec) continue;
      floors.push(spec);
      const part = hiddenPart(storey, filter);
      if (part) hidden.set(spec.key, part);
      if (part === 'all') continue;
      const box = boxes.get(storey) ?? boxOf(storey);
      boxes.set(storey, box);
      shown.set(storey.revisionId, [...(shown.get(storey.revisionId) ?? []), { spec, box }]);
    }
    if (!floors.length) return null;
    const visible = [...shown.values()].flat();
    const { x0, x1, y0, y1 } = visible.length
      ? union(visible.map((item) => item.box))
      : { x0: 0, x1: 0, y0: 0, y1: 0 };
    const low = visible.reduce((value, { spec }) => Math.min(value, spec.slabBottom), Infinity);
    const high = visible.reduce((value, { spec }) => Math.max(value, spec.volumeTop), -Infinity);
    const center: Point2 = [(x0 + x1) / 2, (y0 + y1) / 2];
    return {
      floors,
      hidden,
      center,
      siteModel: true,
      zCenterMm: 0,
      size: { width: x1 - x0, depth: y1 - y0, height: visible.length ? high - low : 0 },
      labels: [...shown].map(([revisionId, items]): IViewerGroupLabel => {
        const box = union(items.map((item) => item.box));
        const top = items.reduce((a, b) => (b.spec.volumeTop > a.spec.volumeTop ? b : a)).spec;
        return {
          key: revisionId,
          text: nameOf(revisionId),
          compactText: nameOf(revisionId),
          floorKey: top.key,
          x: (box.x0 + box.x1) / 2,
          y: top.volumeTop + LABEL_LIFT_M,
          z: -(box.y0 + box.y1) / 2,
        };
      }),
    };
  };
};
