import type {
  CadBuilding3dFloorRead,
  CalcPolyline,
  TenderBuildingLayerRead,
} from '@quantor/api-client';
import * as THREE from 'three';
import { LineMaterial } from 'three/examples/jsm/lines/LineMaterial.js';
import { LineSegments2 } from 'three/examples/jsm/lines/LineSegments2.js';
import { LineSegmentsGeometry } from 'three/examples/jsm/lines/LineSegmentsGeometry.js';

import { cleanOutline, MM_IN_M, type IBuildingFloorSpec } from '@/lib/cad/building3d-geometry';
import { toScenePoint } from '@/lib/cad/floor3d-geometry';
import {
  MEP_PICK_KEY,
  createMepHighlight,
  isEffectivelyVisible,
  mepPickOf,
  type IMepPick,
  type MepPickData,
} from '@/lib/cad/floor3d-mep-pick';
import type { ShellMode } from '@/lib/cad/floor3d-product-materials';
import {
  buildFloor3dRoutes,
  readFloor3dRouteColors,
  type IFloor3dRouteColors,
  type IFloor3dRoutePolyline,
  type IFloor3dRoutes,
  type IFloor3dRoutesFrame,
} from '@/lib/cad/floor3d-routes';

import {
  calcLineOf,
  calcPiecesOf,
  lineRootOf,
  type CalcLinePieces,
  type CalcPartial,
  type ICalcStorey,
} from './calc-line';
import { sourceOf, type ITenderLayerData } from './geometry';
import { placementOf, tenderFloor3dInput, type ITenderFloor3dInput } from './floor3d';
import type { ITenderRef, TenderObject } from './info';
import { floorNumberOf, itemsOnFloor } from './item-floors';
import { elementProducts, polylineProducts, productIndex } from './products';
import { nearOnScreen, type IScreenAim, type IThinSegments } from './thin-pick';
import { viewKeyOf } from './view-key';

/**
 * Слой «Расчёты» в 3D здания (ADR-0051): геометрия расчёта ставится на этаж здания так же, как сам этаж:
 * `R(rotation_deg) · точка вида + offset_mm`, `z` - от чистого пола этажа (`floor_z_mm`). Один план типового
 * этажа - одна постановка: расчёт ставится на тот этаж, ключ вида которого у него есть.
 *
 * Модуль не знает внутренностей просмотрщика: по готовому плану этажей (просмотрщик объекта и колонка «Здание») он строит по группе
 * на этаж в координатах сцены; просмотрщик лишь добавляет группу к группе этажа (разнос этажей
 * двигает расчёт вместе с ним).
 */

/** Ключ вида этажа здания в формате обмена. */
export const floorViewKey = (
  floor: Pick<CadBuilding3dFloorRead, 'revision_id' | 'page_index' | 'view'>,
): string => viewKeyOf(floor.revision_id, floor.page_index, floor.view);

/** Этажи, на которых у расчёта есть геометрия. */
export const floorsOfLayer = (
  layer: Pick<TenderBuildingLayerRead, 'view_keys'>,
  floors: readonly CadBuilding3dFloorRead[],
): CadBuilding3dFloorRead[] =>
  floors.filter((floor) => layer.view_keys.includes(floorViewKey(floor)));

/** Геометрия одного расчёта на одном этаже здания. */
export interface IBuildingCalcItem {
  /** Ключ этажа в плане просмотрщика (`floorKey`). */
  readonly floorKey: string;
  readonly layer: ITenderLayerData;
  /** Номер этажа для линий по перечню `floors`. */
  readonly floor?: string | null;
  /** Не все этажи расчёта в счёте: длина всей линии неполная. */
  readonly partial?: CalcPartial | undefined;
  /** Место этажа в здании: стыки линий между этажами. */
  readonly storey?: ICalcStorey;
}

/** Выбранный в 3D здания объект расчёта: по id, а не по индексу - переживает перечитывание данных. */
export interface IBuildingCalcSelection {
  readonly floorKey: string;
  readonly calcId: string;
  readonly kind: TenderObject['kind'];
  readonly id: string;
  /** Вершина `pts` с фасонной деталью рядом с точкой щелчка. */
  readonly joint: number | null;
  /** Всё, что оказалось под тем же щелчком: строки «Рядом» карточки. */
  readonly bundle?: readonly IBuildingCalcSelection[];
}

/** Щелчок по холсту для поиска тонкой линии. */
export interface IThinAim extends IScreenAim {
  /** Точка закрыта непрозрачной стеной или плитой. */
  readonly hidden: (point: THREE.Vector3) => boolean;
  /** Точное попадание лучом в эти тела не дальше `far`, м. */
  readonly exact: (targets: readonly THREE.Object3D[], far: number) => THREE.Intersection | null;
}

/** То же место того же объекта: другая фасонная деталь или прямой участок - уже другое. */
export const sameCalcObject = (
  a: IBuildingCalcSelection | null,
  b: IBuildingCalcSelection | null,
): boolean =>
  a !== null &&
  b !== null &&
  a.floorKey === b.floorKey &&
  a.calcId === b.calcId &&
  a.kind === b.kind &&
  a.id === b.id &&
  a.joint === b.joint;

/** Объект выбора с источником и изделиями; `null` - расчёт выключен или объекта в данных больше нет. */
export const calcRefOf = (
  items: readonly IBuildingCalcItem[],
  selection: IBuildingCalcSelection,
): ITenderRef | null => {
  const layer = items.find(
    (item) => item.floorKey === selection.floorKey && item.layer.calc_id === selection.calcId,
  )?.layer;
  if (layer === undefined) return null;
  const source = sourceOf(layer);
  if (selection.kind === 'polyline') {
    const data = layer.polylines.find((item) => item.id === selection.id);
    if (data === undefined) return null;
    const products = polylineProducts(data, productIndex(layer.products));
    const line = calcLineOf(items, selection.calcId, selection.floorKey, data) ?? undefined;
    return { source, object: { kind: 'polyline', data }, products, line };
  }
  const data = layer.elements.find((item) => item.id === selection.id);
  if (data === undefined) return null;
  const products = elementProducts(data, productIndex(layer.products));
  return { source, object: { kind: 'element', data }, products };
};

/** Ширина линии для поиска фасонной детали, если своей нет, мм. */
const JOINT_DEFAULT_WIDTH_MM = 100;

/** Фасонная деталь ближе ширины лотка к точке щелчка: номер вершины `pts`; `null` - рядом нет. */
const jointNear = (
  group: THREE.Object3D,
  frame: IFloor3dRoutesFrame,
  line: IFloor3dRoutePolyline,
  point: THREE.Vector3,
): number | null => {
  const width = line.w_mm ?? line.product?.w_mm ?? line.product?.od_mm ?? line.dn_mm;
  let best: number | null = null;
  let distance = (width || JOINT_DEFAULT_WIDTH_MM) / MM_IN_M;
  group.updateWorldMatrix(true, false);
  for (const joint of line.joints ?? []) {
    const [x, y, z] = line.pts[joint.at] ?? [];
    if (x === undefined || y === undefined || z === undefined) continue;
    const vertex = group.localToWorld(
      new THREE.Vector3(...toScenePoint(x, y, frame.baseZMm + z, frame.center)),
    );
    const far = vertex.distanceTo(point);
    if (far < distance) {
      distance = far;
      best = joint.at;
    }
  }
  return best;
};

/** Номер полилинии входа по самой линии расчёта. */
const lineIndexOf = (input: ITenderFloor3dInput): ReadonlyMap<CalcPolyline, number> => {
  const lines = new Map<CalcPolyline, number>();
  input.polylines.forEach((item, index) => {
    const object = item.tender?.object;
    if (object?.kind === 'polyline') lines.set(object.data, index);
  });
  return lines;
};

/**
 * Тела полилиний, вырезанные из слитых мешей по карте треугольников: геометрию заново не строим.
 * Линии без тела (рисуются отрезком) в выбор не входят и не подсвечиваются.
 */
const slicesOf = (
  pickables: readonly THREE.Object3D[],
  wanted: ReadonlySet<number>,
): THREE.BufferGeometry[] => {
  const slices: THREE.BufferGeometry[] = [];
  for (const mesh of pickables) {
    const data = mesh.userData[MEP_PICK_KEY] as MepPickData | undefined;
    if (data?.kind !== 'route' || !(mesh instanceof THREE.Mesh)) continue;
    const { index, attributes } = mesh.geometry as THREE.BufferGeometry;
    const position = attributes.position;
    if (position === undefined) continue;
    data.indices.forEach((polyline, at) => {
      if (!wanted.has(polyline)) return;
      const start = (data.starts[at] ?? 0) * 3;
      const end = (data.starts[at + 1] ?? data.total) * 3;
      const values = new Float32Array((end - start) * 3);
      for (let i = start; i < end; i += 1) {
        const vertex = index === null ? i : index.getX(i);
        const out = (i - start) * 3;
        values[out] = position.getX(vertex);
        values[out + 1] = position.getY(vertex);
        values[out + 2] = position.getZ(vertex);
      }
      const slice = new THREE.BufferGeometry();
      slice.setAttribute('position', new THREE.BufferAttribute(values, 3));
      slices.push(slice);
    });
  }
  return slices;
};

/** Ширина осевой выбранной линии, пикселей экрана. */
const HIGHLIGHT_PX = 4;
/** Осевая рисуется после всего, в том числе прозрачных плит. */
const HIGHLIGHT_ORDER = 20;
/** Допуск щелчка по тонкой линии, пикселей. */
const THIN_PX = 6;
/** Линии одного пучка: не дальше друг от друга, м. */
const BUNDLE_M = 0.5;
const BUNDLE_LIMIT = 12;
/** Лоток, щит и крепление уступают линии внутри или не глубже этого по лучу за ближней гранью, м. */
const YIELD_M = 0.3;
/** Тело ближе линии на меньшее - не «перед» ней, м. */
const FRONT_SLACK_M = 0.02;
/** Сколько ближайших проверять на видимость: каждая проверка - луч по зданию. */
const VISIBLE_TRIES = 24;

/** Отрезки полилиний входа в координатах группы этажа. */
const segmentsOf = (
  input: ITenderFloor3dInput,
  frame: IFloor3dRoutesFrame,
  indices: Iterable<number>,
): number[] => {
  const out: number[] = [];
  for (const index of indices) {
    let last: readonly number[] | null = null;
    for (const [x = 0, y = 0, z = 0] of input.polylines[index]?.pts ?? []) {
      const next = toScenePoint(x, y, frame.baseZMm + z, frame.center);
      if (last !== null) out.push(...last, ...next);
      last = next;
    }
  }
  return out;
};

/** Кабели и трубы, а из элементов - гильзы: то, что на экране тоньше пикселя. */
const thinOf = (input: ITenderFloor3dInput, frame: IFloor3dRoutesFrame) => {
  const positions: number[] = [];
  const owners: number[] = [];
  const refs: IThinRef[] = [];
  const add = (ref: IThinRef, segments: readonly number[]): void => {
    for (let i = 0; i < segments.length; i += 6) owners.push(refs.length);
    positions.push(...segments);
    refs.push(ref);
  };
  input.polylines.forEach((item, index) => {
    const object = item.tender?.object;
    if (object?.kind !== 'polyline') return;
    const { kind, id } = object.data;
    if (kind === 'cable' || kind === 'pipe') {
      add({ kind: 'polyline', id, line: index }, segmentsOf(input, frame, [index]));
    }
  });
  for (const item of input.elements) {
    const object = item.tender?.object;
    if (object?.kind !== 'element' || object.data.type !== 'sleeve') continue;
    const [x = 0, y = 0, z = 0] = item.pos;
    const [ux = 0, uy = 0, uz = 0] = item.axis;
    // Ось - единичный вектор × 1000, поэтому полдлины делятся на 2000.
    const half = (item.length_mm ?? 0) / 2000;
    add({ kind: 'element', id: object.data.id }, [
      ...toScenePoint(x - ux * half, y - uy * half, frame.baseZMm + z - uz * half, frame.center),
      ...toScenePoint(x + ux * half, y + uy * half, frame.baseZMm + z + uz * half, frame.center),
    ]);
  }
  return { positions: new Float32Array(positions), owners: new Int32Array(owners), refs };
};

/** Широкая осевая выбранных кусков: видна сквозь лоток и плиты. */
const wideLine = (segments: number[], color: string) => {
  const geometry = new LineSegmentsGeometry().setPositions(segments);
  const material = new LineMaterial({
    color: new THREE.Color(color).getHex(),
    linewidth: HIGHLIGHT_PX,
    depthTest: false,
    depthWrite: false,
    // Прозрачный проход при полной непрозрачности: иначе прозрачные плиты легли бы поверх.
    transparent: true,
    opacity: 1,
  });
  const line = new LineSegments2(geometry, material);
  line.renderOrder = HIGHLIGHT_ORDER;
  return {
    line,
    dispose: () => {
      geometry.dispose();
      material.dispose();
    },
  };
};

/** Только это уступает тонкой линии: в нём или за ним она и лежит. */
const yieldsToLine = (
  items: readonly IBuildingCalcItem[],
  found: IBuildingCalcSelection,
): boolean => {
  const layer = items.find(
    (item) => item.floorKey === found.floorKey && item.layer.calc_id === found.calcId,
  )?.layer;
  if (found.kind === 'polyline') {
    const kind = layer?.polylines.find((item) => item.id === found.id)?.kind;
    return kind === 'tray' || kind === 'box';
  }
  const element = layer?.elements.find((item) => item.id === found.id);
  return element?.type === 'support' || element?.type === 'sleeve' || element?.subtype === 'panel';
};

/** Сдвиг из системы здания (мм) в систему сцены (м): `scene = building / 1000 + shift`. */
export interface ISceneShift {
  readonly u: number;
  readonly v: number;
  readonly h: number;
}

/**
 * Сдвиг этажа в плане просмотрщика. Берётся из самого плана - первая вершина контура этажа в мм и в
 * метрах плана, высота плиты: так же верно и для одного здания, и для «Весь объект» с раскладкой групп.
 * `null` - контура нет.
 */
export const sceneShiftOf = (spec: IBuildingFloorSpec): ISceneShift | null => {
  const outline = cleanOutline(spec.floor.outline);
  const first = outline?.[0];
  const shell = spec.shell[0];
  if (first === undefined || shell === undefined) return null;
  return {
    u: shell[0] - first[0] / MM_IN_M,
    v: shell[1] - first[1] / MM_IN_M,
    h: spec.slabTop - spec.floor.base_z_mm / MM_IN_M,
  };
};

/** Группы сцены с геометрией расчётов: между вызовами живут и перестраиваются только изменённые. */
export interface IBuildingCalcCache {
  /**
   * Привести группы к набору расчётов. Геометрия пары «этаж + расчёт» строится заново только при смене её
   * данных, места этажа в сцене или темы. Возвращает группу сцены по ключу этажа (каждый раз новый
   * `Map`, сами группы прежние); этаж без расчёта группы не получает.
   */
  readonly sync: (
    plan: { readonly floors: readonly IBuildingFloorSpec[] } | null,
    items: readonly IBuildingCalcItem[],
    theme: string,
    /** Этаж, на котором строятся мелкие крепления (выбранный). */
    clipFloor?: string | null,
    /** Содержимое труб и коробов на всех этажах, а не только на выбранном. */
    allContents?: boolean,
  ) => ReadonlyMap<string, THREE.Group>;
  /** Вид оболочек у построенных и будущих расчётов, без пересборки. */
  readonly setShells: (mode: ShellMode) => void;
  /** Где-то крепления не построены: их больше предела. */
  readonly clipsOverflow: () => boolean;
  /** Тела всех построенных расчётов, по которым работает выбор. */
  readonly pickables: () => readonly THREE.Object3D[];
  /** Объект под попаданием луча; `null` - не тело расчёта. */
  readonly find: (hit: THREE.Intersection) => IBuildingCalcSelection | null;
  /**
   * Подсветить объект (`null` - снять); выбор переживает перестройку. `lineItems` - расчёты со всеми
   * этажами линии, в том числе не показанными: по ним связность; нет - по построенным.
   */
  readonly highlight: (
    selection: IBuildingCalcSelection | null,
    lineItems?: readonly IBuildingCalcItem[] | null,
  ) => void;
  /** Кабель, труба или гильза не дальше 6 пикселей от курсора; `null` - щелчок решает точный луч. */
  readonly pickThin: (
    aim: IThinAim,
  ) => { readonly selection: IBuildingCalcSelection; readonly point: THREE.Vector3 } | null;
  /** Габарит выделенного объекта в координатах сцены; `null` - выбора нет или он не построен. */
  readonly highlightBox: () => THREE.Box3 | null;
  readonly dispose: () => void;
}

interface ICachedCalc {
  readonly layer: ITenderLayerData;
  readonly place: string;
  readonly theme: string;
  readonly clips: boolean;
  readonly contents: boolean;
  readonly input: ITenderFloor3dInput;
  readonly frame: IFloor3dRoutesFrame;
  /** `null` - рисовать нечего: пустой результат тоже помнится. */
  readonly built: IFloor3dRoutes | null;
  /** Номера полилиний входа: считаются один раз при сборке. */
  readonly lines: ReadonlyMap<CalcPolyline, number>;
  readonly accent: string;
  /** Сейчас подсвечен объект этой пары. */
  lit: boolean;
  /** Подсветка сверх построителя: остальные куски линии и широкая осевая поверх всего. */
  extra: {
    readonly id: string;
    readonly group: THREE.Group;
    readonly dispose: () => void;
  } | null;
  /** Отрезки тонких линий для щелчка: собираются вместе с геометрией, первый щелчок не ждёт. */
  readonly thin: IThinSegments & { readonly refs: readonly IThinRef[] };
}

interface IThinRef {
  readonly kind: TenderObject['kind'];
  readonly id: string;
  /** Номер полилинии входа: по нему ищется фасонная деталь. */
  readonly line?: number;
}

/** Всё, от чего зависит геометрия расчёта на этаже; подписи версии и расчёта на неё не влияют. */
const sameGeometry = (a: ITenderLayerData, b: ITenderLayerData): boolean =>
  a.version_id === b.version_id &&
  a.system === b.system &&
  a.polylines === b.polylines &&
  a.elements === b.elements &&
  a.products === b.products;

/** При большем числе этажей с расчётами содержимое строится только на выбранном. */
const CONTENT_FLOORS_LIMIT = 3;

/**
 * Слои расчётов независимы: у каждого свои меши, а фасонина у стыка ищется только в своём слое. Поэтому
 * сборка по одному расчёту даёт ту же картинку, что и сборка этажа целиком.
 */
export const createBuildingCalcCache = (): IBuildingCalcCache => {
  let live = new Map<string, Map<string, ICachedCalc>>();
  const groups = new Map<string, THREE.Group>();
  let shells: ShellMode = 'solid';
  let selected: IBuildingCalcSelection | null = null;
  /** Последний набор расчётов: по нему связность линии. */
  let data: readonly IBuildingCalcItem[] = [];
  let linked: readonly IBuildingCalcItem[] | null = null;

  const pickOfSelection = (floor: string, calcId: string, cached: ICachedCalc): IMepPick | null => {
    if (selected === null || selected.floorKey !== floor || selected.calcId !== calcId) return null;
    const { kind, id } = selected;
    const list = kind === 'polyline' ? cached.input.polylines : cached.input.elements;
    const index = list.findIndex((item) => item.tender?.object.data.id === id);
    return index < 0 ? null : { kind: kind === 'polyline' ? 'route' : 'element', index };
  };
  /** Связная линия выбранного куска; `null` - выбран не кусок линии или его этаж не построен. */
  const selectedLine = (): CalcLinePieces | null => {
    if (selected === null || selected.kind !== 'polyline') return null;
    const { floorKey, calcId, id } = selected;
    const all = linked ?? data;
    const layer = all.find(
      (item) => item.floorKey === floorKey && item.layer.calc_id === calcId,
    )?.layer;
    const picked = layer?.polylines.find((item) => item.id === id);
    return picked === undefined ? null : calcPiecesOf(all, calcId, floorKey, picked);
  };
  const clearExtra = (cached: ICachedCalc): void => {
    if (cached.extra === null) return;
    cached.built?.group.remove(cached.extra.group);
    cached.extra.dispose();
    cached.extra = null;
  };
  /** Остальные куски линии телами (щёлкнутый подсвечен построителем) и осевая всех выбранных. */
  const lightExtra = (
    cached: ICachedCalc,
    pieces: ReadonlySet<CalcPolyline> | undefined,
    pick: IMepPick | null,
  ): void => {
    const rest = new Set<number>();
    for (const line of pieces ?? []) {
      const index = cached.lines.get(line);
      if (index !== undefined && index !== pick?.index) rest.add(index);
    }
    const own = pick?.kind === 'route' ? [pick.index] : [];
    const all = [...own, ...rest];
    const id = all.length === 0 ? '' : `${own.length}:${all.join()}`;
    if ((cached.extra?.id ?? '') === id) return;
    clearExtra(cached);
    if (id === '' || cached.built === null) return;
    const group = new THREE.Group();
    const bodies =
      rest.size === 0
        ? null
        : createMepHighlight(slicesOf(cached.built.pickables, rest), cached.accent);
    if (bodies !== null) group.add(bodies.group);
    const segments = segmentsOf(cached.input, cached.frame, all);
    const axis = segments.length === 0 ? null : wideLine(segments, cached.accent);
    if (axis !== null) group.add(axis.line);
    cached.built.group.add(group);
    cached.extra = {
      id,
      group,
      dispose: () => {
        bodies?.dispose();
        axis?.dispose();
      },
    };
  };
  const applyHighlight = (): void => {
    const line = selectedLine();
    for (const [floor, calcs] of live) {
      for (const [calcId, cached] of calcs) {
        const pick = pickOfSelection(floor, calcId, cached);
        lightExtra(cached, calcId === selected?.calcId ? line?.get(floor) : undefined, pick);
        if (pick === null && !cached.lit) continue;
        cached.built?.setHighlight(pick);
        cached.lit = pick !== null;
      }
    }
  };

  const drop = (floor: string, cached: ICachedCalc): void => {
    clearExtra(cached);
    if (cached.built === null) return;
    groups.get(floor)?.remove(cached.built.group);
    cached.built.dispose();
  };

  const sync: IBuildingCalcCache['sync'] = (
    plan,
    items,
    theme,
    clipFloor = null,
    allContents = false,
  ) => {
    data = items;
    const byFloor = new Map<string, ITenderLayerData[]>();
    for (const { floorKey, layer } of items) {
      const list = byFloor.get(floorKey);
      if (list === undefined) byFloor.set(floorKey, [layer]);
      else list.push(layer);
    }
    // Чтение токенов темы пересчитывает стили страницы: один раз на систему, а не на каждый этаж.
    const colors = new Map<string, IFloor3dRouteColors>();
    const colorsOf = (tokens: Readonly<Record<string, string>>): IFloor3dRouteColors => {
      const key = JSON.stringify(tokens);
      const known = colors.get(key) ?? readFloor3dRouteColors(tokens);
      colors.set(key, known);
      return known;
    };

    const floorCount = (plan?.floors ?? []).filter((spec) => byFloor.has(spec.key)).length;
    const everywhere = allContents || floorCount <= CONTENT_FLOORS_LIMIT;

    const next = new Map<string, Map<string, ICachedCalc>>();
    for (const spec of plan?.floors ?? []) {
      const layers = byFloor.get(spec.key);
      const shift = layers === undefined ? null : sceneShiftOf(spec);
      if (layers === undefined || shift === null) continue;
      const placement = placementOf(spec.floor);
      const place = JSON.stringify([
        shift,
        placement,
        spec.floor.floor_z_mm,
        floorNumberOf(spec.floor.label),
      ]);
      const kept = new Map<string, ICachedCalc>();
      next.set(spec.key, kept);
      for (const layer of layers) {
        const known = live.get(spec.key)?.get(layer.calc_id);
        // Крепления - только у выбранного этажа: при смене выбора перестраивается лишь эта пара.
        const clips =
          spec.key === clipFloor &&
          layer.polylines.some((line) => line.clip && (line.clip_step_mm ?? 0) > 0);
        const contents =
          (everywhere || spec.key === clipFloor) &&
          layer.polylines.some((line) => line.contents?.length);
        if (
          known?.place === place &&
          known.theme === theme &&
          known.clips === clips &&
          known.contents === contents &&
          sameGeometry(known.layer, layer)
        ) {
          kept.set(layer.calc_id, known);
          continue;
        }
        const input = tenderFloor3dInput(
          [itemsOnFloor(layer, floorNumberOf(spec.floor.label))],
          placement,
        );
        // `toScenePoint`: u = (x - cx) / 1000, h = (z - cz) / 1000, Z сцены = -(y - cy) / 1000.
        const frame: IFloor3dRoutesFrame = {
          center: { x: -shift.u * MM_IN_M, y: -shift.v * MM_IN_M, z: -shift.h * MM_IN_M },
          // Z пакета - от чистого пола; плиты и стены АР стоят от `base_z_mm`.
          baseZMm: spec.floor.floor_z_mm,
        };
        const palette = colorsOf(input.layerTokens);
        const built =
          input.polylines.length === 0 && input.elements.length === 0
            ? null
            : buildFloor3dRoutes(input.polylines, palette, frame, input.elements, {
                shells,
                clips,
                contents,
              });
        kept.set(layer.calc_id, {
          layer,
          place,
          theme,
          clips,
          contents,
          input,
          frame,
          built,
          lines: lineIndexOf(input),
          thin: thinOf(input, frame),
          accent: palette.accent,
          lit: false,
          extra: null,
        });
        if (built === null) continue;
        for (const mesh of built.pickables) {
          if (mesh instanceof THREE.Mesh && !(mesh instanceof THREE.InstancedMesh)) {
            (mesh.geometry as THREE.BufferGeometry).computeBoundingBox();
          }
        }
        const group = groups.get(spec.key) ?? new THREE.Group();
        groups.set(spec.key, group);
        group.add(built.group);
      }
    }

    for (const [floor, calcs] of live) {
      for (const [calcId, cached] of calcs) {
        if (next.get(floor)?.get(calcId) !== cached) drop(floor, cached);
      }
    }
    for (const [floor, group] of groups) if (group.children.length === 0) groups.delete(floor);
    live = next;
    applyHighlight();
    return new Map(groups);
  };

  const entries = (): [string, string, ICachedCalc][] =>
    [...live].flatMap(([floor, calcs]) =>
      [...calcs].map(([calcId, cached]): [string, string, ICachedCalc] => [floor, calcId, cached]),
    );

  const find: IBuildingCalcCache['find'] = (hit) => {
    const pick = mepPickOf(hit);
    if (pick === null) return null;
    for (const [floorKey, calcId, { built, input, frame }] of entries()) {
      if (built === null || !built.pickables.includes(hit.object)) continue;
      const line = pick.kind === 'route' ? input.polylines[pick.index] : undefined;
      const ref = (line ?? input.elements[pick.index])?.tender;
      if (!ref) return null;
      const { kind, data } = ref.object;
      const joint = line ? jointNear(built.group, frame, line, hit.point) : null;
      return { floorKey, calcId, kind, id: data.id, joint };
    }
    return null;
  };

  const pickThin: IBuildingCalcCache['pickThin'] = (aim) => {
    const shown = entries().filter(
      ([, , cached]) => cached.built !== null && isEffectivelyVisible(cached.built.group),
    );
    const near = shown.flatMap(([floorKey, calcId, cached]) => {
      const { thin, built } = cached;
      if (built === null) return [];
      built.group.updateWorldMatrix(true, false);
      return nearOnScreen(thin, built.group.matrixWorld, aim, THIN_PX).flatMap((found) => {
        const ref = thin.refs[found.owner];
        if (ref === undefined) return [];
        const { kind, id, line } = ref;
        const selection: IBuildingCalcSelection = { floorKey, calcId, kind, id, joint: null };
        return [{ ...found, selection, line, cached }];
      });
    });
    // Ближе к курсору; в пределах пикселя - ближе к глазу.
    near.sort((a, b) => Math.round(a.px) - Math.round(b.px) || a.depth - b.depth);
    let first = near.slice(0, VISIBLE_TRIES).find((item) => !aim.hidden(item.point));
    if (first === undefined) return null;
    const distance = first.point.distanceTo(aim.camera.position);
    // Точный луч по всем показанным этажам: перед линией может стоять тело другого этажа.
    const hit = aim.exact(
      shown.flatMap(([, , cached]) => cached.built?.pickables ?? []),
      distance + YIELD_M,
    );
    let exact = hit === null ? null : find(hit);
    if (hit !== null && exact !== null) {
      const { floorKey, calcId, kind, id } = exact;
      const itself = near.find(
        ({ selection }) =>
          selection.floorKey === floorKey &&
          selection.calcId === calcId &&
          selection.kind === kind &&
          selection.id === id,
      );
      if (itself !== undefined) {
        // Луч попал в саму тонкую линию.
        first = itself;
        exact = null;
      } else {
        const holds = yieldsToLine(data, exact) && distance - hit.distance <= YIELD_M;
        if (!holds && hit.distance < distance - FRONT_SLACK_M) return null;
      }
    }
    const lines = new Set<string>();
    const bundle: IBuildingCalcSelection[] = [];
    for (const { selection, point } of [first, ...near]) {
      const { calcId, id } = selection;
      const name = `${calcId}|${lineRootOf(id)}`;
      if (lines.has(name) || point.distanceTo(first.point) > BUNDLE_M) continue;
      lines.add(name);
      bundle.push(selection);
      if (bundle.length >= BUNDLE_LIMIT) break;
    }
    if (exact !== null && !lines.has(`${exact.calcId}|${lineRootOf(exact.id)}`)) {
      bundle.push({ ...exact, joint: null });
    }
    const { cached, line, point } = first;
    const polyline = line === undefined ? undefined : cached.input.polylines[line];
    const joint =
      polyline && cached.built
        ? jointNear(cached.built.group, cached.frame, polyline, point)
        : null;
    return { selection: { ...first.selection, joint, bundle }, point };
  };

  return {
    sync,
    find,
    pickThin,
    setShells: (mode) => {
      shells = mode;
      for (const [, , cached] of entries()) cached.built?.setShells(mode);
    },
    clipsOverflow: () => entries().some(([, , cached]) => cached.built?.clipsOverflow),
    pickables: () => entries().flatMap(([, , cached]) => cached.built?.pickables ?? []),
    highlight: (selection, lineItems = null) => {
      selected = selection;
      linked = lineItems;
      applyHighlight();
    },
    highlightBox: () => {
      for (const [, , cached] of entries()) {
        const box = cached.lit ? (cached.built?.highlightBox() ?? null) : null;
        if (box !== null) return box;
      }
      return null;
    },
    dispose: () => void sync(null, [], ''),
  };
};
