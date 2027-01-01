import type { CalcPolyline } from '@quantor/api-client';

import { placeVertex, type ITenderPlacement } from './floor3d';

/**
 * Линия расчёта целиком. Кабель от щита до щита лежит кусками по этажам и участками (`~2`, `~т`, `~л`).
 * Куски с общим корнем номера на одном этаже - одна линия; между этажами и между повторами листа
 * (`@k`) - только если сходятся стыками: на типовых этажах номер повторяется у разных линий.
 * Чистые функции без React и сцены.
 */

/** Корень номера без хвостов куска и повтора листа - как `base_id` в `tools/eom_ss/control.py`. */
export const lineRootOf = (id: string): string => (id.split('@')[0] ?? id).replace(/[~^].*$/, '');

/** Метка повтора на листе (`@k`); нет - пусто. */
const repeatOf = (id: string): string => /@[^~^]*/.exec(id)?.[0] ?? '';

/** Виды, которые складываются в линию; участок в трубе - та же линия, что и кабель. */
const LINE_GROUPS: Readonly<Record<string, string>> = {
  cable: 'wire',
  pipe: 'wire',
  tray: 'tray',
  riser: 'riser',
  box: 'box',
};

/** Ключ линии внутри расчёта; `null` - этот вид по кускам не собирается. */
export const lineKeyOf = (line: Pick<CalcPolyline, 'id' | 'kind'>): string | null => {
  const group = LINE_GROUPS[line.kind];
  return group === undefined ? null : `${group}|${lineRootOf(line.id)}`;
};

export interface ICalcRoute {
  readonly from: string;
  readonly to: string;
}

/** «К4.РП3-3: откуда → куда; справка»; нет стрелки или номер чужой - `null`, ничего не додумывается. */
export const routeOf = (note: string | null | undefined, root: string): ICalcRoute | null => {
  const head = `${root}:`;
  if (!note?.startsWith(head)) return null;
  const [path = ''] = note.slice(head.length).split(';');
  const [from, to, ...rest] = path.split('→').map((part) => part.trim());
  return from && to && rest.length === 0 ? { from, to } : null;
};

/** Длина полилинии по 3D-сегментам, м (вершины в мм). */
export const lengthM = (pts: CalcPolyline['pts']): number => {
  let total = 0;
  for (let i = 1; i < pts.length; i += 1) {
    const a = pts[i - 1];
    const b = pts[i];
    if (a === undefined || b === undefined) continue;
    total += Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]);
  }
  return total / 1000;
};

/** Перечень этажей: «−1…10», «2, 4…6». Нулевого этажа нет: за −1 идёт 1. */
export const floorsText = (numbers: readonly string[], unnumbered = 0): string => {
  const sorted = [...new Set(numbers.map(Number))].sort((a, b) => a - b);
  const runs: [number, number][] = [];
  for (const value of sorted) {
    const run = runs.at(-1);
    if (run && (value === run[1] + 1 || (run[1] === -1 && value === 1))) run[1] = value;
    else runs.push([value, value]);
  }
  const name = (value: number): string => String(value).replace('-', '−');
  const parts = runs.map(([a, b]) => {
    if (a === b) return name(a);
    // Два соседних этажа - перечнем; за −1 идёт 1.
    const next = b === a + 1 || (a === -1 && b === 1);
    return next ? `${name(a)}, ${name(b)}` : `${name(a)}…${name(b)}`;
  });
  if (unnumbered > 0) {
    parts.push(parts.length > 0 ? `ещё без номера: ${unnumbered}` : `без номера: ${unnumbered}`);
  }
  return parts.join(', ');
};

/** Место этажа в здании: по нему стыкуются куски соседних этажей. */
export interface ICalcStorey {
  /** Чистый пол: от него отсчитан Z пакета. */
  readonly floorZMm: number;
  /** Низ плиты под этажом; плита занимает высоты от него до чистого пола. */
  readonly slabBottomMm: number;
  readonly placement: ITenderPlacement;
}

/**
 * Что у расчёта не в счёте: виды открытой группы ещё грузятся (`loading`), догружаются этажи вне неё
 * для выбранной линии (`pending`) или их нет (`hidden`).
 */
export type CalcPartial = 'loading' | 'pending' | 'hidden';

export const partialOf = (
  viewKeys: readonly string[],
  shown: ReadonlySet<string>,
  loading: boolean,
): CalcPartial | undefined => {
  if (loading) return 'loading';
  return viewKeys.every((key) => shown.has(key)) ? undefined : 'hidden';
};

/** Расчёт на одном этаже здания - то, что нужно для сборки линии. */
export interface ICalcLineItem {
  readonly floorKey: string;
  /** Номер этажа; `null` - не определён: тогда на этаже только общие для листа линии. */
  readonly floor?: string | null;
  readonly partial?: CalcPartial | undefined;
  /** Без места этажа с другими этажами ничего не стыкуется. */
  readonly storey?: ICalcStorey;
  readonly layer: { readonly calc_id: string; readonly polylines: readonly CalcPolyline[] };
}

export interface ICalcLineSummary {
  readonly route: ICalcRoute | null;
  /** Линия из одного куска: показывается просто «Длина». */
  readonly single: boolean;
  readonly totalM: number;
  readonly floorM: number;
  readonly floors: string;
  readonly partial: CalcPartial | undefined;
}

/** Куски одной связной линии по этажам (`floorKey`). */
export type CalcLinePieces = ReadonlyMap<string, ReadonlySet<CalcPolyline>>;

/** Индекс «ключ линии -> куски» на массив полилиний: один раз на загруженные данные. */
const indexes = new WeakMap<
  readonly CalcPolyline[],
  ReadonlyMap<string, readonly CalcPolyline[]>
>();

const indexOf = (
  polylines: readonly CalcPolyline[],
): ReadonlyMap<string, readonly CalcPolyline[]> => {
  const known = indexes.get(polylines);
  if (known !== undefined) return known;
  const index = new Map<string, CalcPolyline[]>();
  for (const line of polylines) {
    const key = lineKeyOf(line);
    if (key === null) continue;
    const list = index.get(key);
    if (list === undefined) index.set(key, [line]);
    else list.push(line);
  }
  indexes.set(polylines, index);
  return index;
};

/** Стык в плане и по высоте, мм. */
const JOINT_MM = 50;
/** Разрыв лотка стояка или короба в толще плиты: по высоте, мм. */
const SLAB_GAP_MM = 450;

interface IPiece {
  readonly floorKey: string;
  readonly line: CalcPolyline;
  readonly storey: ICalcStorey | undefined;
}

interface IEnd {
  readonly piece: number;
  readonly x: number;
  readonly y: number;
  readonly z: number;
  readonly storey: ICalcStorey;
  /** Лоток или короб: в толще плиты прерывается. */
  readonly broken: boolean;
}

/** Концы куска в системе здания. */
const endsOf = ({ line, storey }: IPiece, piece: number): IEnd[] => {
  if (storey === undefined) return [];
  return [line.pts[0], line.pts.at(-1)].flatMap((point) => {
    if (point === undefined) return [];
    const [x, y, z] = placeVertex(storey.placement, point);
    const broken = line.kind === 'tray' || line.kind === 'box';
    return [{ piece, x, y, z: storey.floorZMm + z, storey, broken }];
  });
};

const joined = (a: IEnd, b: IEnd): boolean => {
  if (Math.hypot(a.x - b.x, a.y - b.y) > JOINT_MM) return false;
  const gap = Math.abs(a.z - b.z);
  if (gap <= JOINT_MM) return true;
  // Кабель и труба в плите непрерывны (идут в гильзе); прерываются только лоток и короб.
  if (!a.broken || !b.broken) return false;
  const [low, high] = [Math.min(a.z, b.z), Math.max(a.z, b.z)];
  return (
    gap <= SLAB_GAP_MM &&
    [a.storey, b.storey].some((s) => high > s.slabBottomMm && low < s.floorZMm)
  );
};

/** Связные части кусков: этаж с повтором листа - сразу вместе, остальное - по стыкам концов. */
const componentsOf = (pieces: readonly IPiece[]): number[] => {
  const parent = pieces.map((_, i) => i);
  const find = (i: number): number => {
    let at = i;
    while (parent[at] !== at) {
      const up = parent[parent[at] ?? at] ?? at;
      parent[at] = up;
      at = up;
    }
    return at;
  };
  const unite = (a: number, b: number): void => {
    parent[find(a)] = find(b);
  };
  const sheets = new Map<string, number>();
  // Концы по клеткам плана шириной в допуск: соседей ищем только рядом.
  const cells = new Map<string, IEnd[]>();
  pieces.forEach((piece, i) => {
    const sheet = `${piece.floorKey}|${repeatOf(piece.line.id)}`;
    const first = sheets.get(sheet);
    if (first === undefined) sheets.set(sheet, i);
    else unite(i, first);
    for (const end of endsOf(piece, i)) {
      const cx = Math.floor(end.x / JOINT_MM);
      const cy = Math.floor(end.y / JOINT_MM);
      for (let dx = -1; dx <= 1; dx += 1) {
        for (let dy = -1; dy <= 1; dy += 1) {
          for (const other of cells.get(`${cx + dx}:${cy + dy}`) ?? []) {
            if (joined(end, other)) unite(i, other.piece);
          }
        }
      }
      const key = `${cx}:${cy}`;
      const cell = cells.get(key);
      if (cell === undefined) cells.set(key, [end]);
      else cell.push(end);
    }
  });
  return pieces.map((_, i) => find(i));
};

type ILineParts = ReadonlyMap<string, ReadonlyMap<CalcPolyline, CalcLinePieces>>;

/** Связность линии на набор данных: считается при первом обращении, дальше берётся готовой. */
const connections = new WeakMap<readonly ICalcLineItem[], Map<string, ILineParts>>();

const partsOf = (items: readonly ICalcLineItem[], calcId: string, key: string): ILineParts => {
  const byLine = connections.get(items) ?? new Map<string, ILineParts>();
  connections.set(items, byLine);
  const id = `${calcId}|${key}`;
  const known = byLine.get(id);
  if (known !== undefined) return known;
  const pieces: IPiece[] = [];
  for (const item of items) {
    if (item.layer.calc_id !== calcId) continue;
    const floor = item.floor ?? null;
    for (const line of indexOf(item.layer.polylines).get(key) ?? []) {
      if (line.floors && (floor === null || !line.floors.includes(floor))) continue;
      pieces.push({ floorKey: item.floorKey, line, storey: item.storey });
    }
  }
  const roots = componentsOf(pieces);
  const components = new Map<number, Map<string, Set<CalcPolyline>>>();
  const result = new Map<string, Map<CalcPolyline, CalcLinePieces>>();
  pieces.forEach(({ floorKey, line }, i) => {
    const root = roots[i] ?? i;
    const component = components.get(root) ?? new Map<string, Set<CalcPolyline>>();
    components.set(root, component);
    const own = component.get(floorKey) ?? new Set<CalcPolyline>();
    component.set(floorKey, own.add(line));
    const floor = result.get(floorKey) ?? new Map<CalcPolyline, CalcLinePieces>();
    result.set(floorKey, floor.set(line, component));
  });
  byLine.set(id, result);
  return result;
};

/** Связная линия щёлкнутого куска; `null` - вид по кускам не собирается. */
export const calcPiecesOf = (
  items: readonly ICalcLineItem[],
  calcId: string,
  floorKey: string,
  picked: CalcPolyline,
): CalcLinePieces | null => {
  const key = lineKeyOf(picked);
  if (key === null) return null;
  return partsOf(items, calcId, key).get(floorKey)?.get(picked) ?? null;
};

/** Сводка для карточки; `null` - один кусок, и добавить к его длине нечего. */
export const calcLineOf = (
  items: readonly ICalcLineItem[],
  calcId: string,
  floorKey: string,
  picked: CalcPolyline,
): ICalcLineSummary | null => {
  const component = calcPiecesOf(items, calcId, floorKey, picked);
  if (component === null) return null;
  const root = lineRootOf(picked.id);
  let route = routeOf(picked.note, root);
  let pieces = 0;
  let totalM = 0;
  let floorM = 0;
  const numbers: string[] = [];
  let unnumbered = 0;
  let partial: CalcPartial | undefined;
  for (const item of items) {
    if (item.layer.calc_id !== calcId) continue;
    if (item.partial === 'loading' || partial === undefined) partial = item.partial ?? partial;
    const lines = component.get(item.floorKey);
    if (lines === undefined) continue;
    if (item.floor == null) unnumbered += 1;
    else numbers.push(item.floor);
    for (const line of lines) {
      const length = lengthM(line.pts);
      pieces += 1;
      totalM += length;
      if (item.floorKey === floorKey) floorM += length;
      route ??= routeOf(line.note, root);
    }
  }
  // Пока догружаются этажи, кусок один ещё не значит, что линия из одного.
  const single = pieces <= 1 && partial !== 'pending';
  if (single && route === null && partial === undefined) return null;
  const floors = floorsText(numbers, unnumbered);
  return { route, single, totalM, floorM, floors, partial };
};
