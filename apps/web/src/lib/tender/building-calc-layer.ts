import type { CadBuilding3dFloorRead, TenderBuildingLayerRead } from '@quantor/api-client';
import * as THREE from 'three';

import { cleanOutline, MM_IN_M, type IBuildingFloorSpec } from '@/lib/cad/building3d-geometry';
import { toScenePoint } from '@/lib/cad/floor3d-geometry';
import { mepPickOf, type IMepPick } from '@/lib/cad/floor3d-mep-pick';
import type { ShellMode } from '@/lib/cad/floor3d-product-materials';
import {
  buildFloor3dRoutes,
  readFloor3dRouteColors,
  type IFloor3dRouteColors,
  type IFloor3dRoutePolyline,
  type IFloor3dRoutes,
  type IFloor3dRoutesFrame,
} from '@/lib/cad/floor3d-routes';

import { sourceOf, type ITenderLayerData } from './geometry';
import { placementOf, tenderFloor3dInput, type ITenderFloor3dInput } from './floor3d';
import type { ITenderRef, TenderObject } from './info';
import { floorNumberOf, itemsOnFloor } from './item-floors';
import { elementProducts, polylineProducts, productIndex } from './products';
import { viewKeyOf } from './view-key';

/**
 * Слой «Расчёты» в 3D здания (ADR-0051): геометрия расчёта ставится на этаж здания так же, как сам этаж:
 * `R(rotation_deg) · точка вида + offset_mm`, `z` - от отметки этажа (`base_z_mm`). Один план типового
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
}

/** Выбранный в 3D здания объект расчёта: по id, а не по индексу - переживает перечитывание данных. */
export interface IBuildingCalcSelection {
  readonly floorKey: string;
  readonly calcId: string;
  readonly kind: TenderObject['kind'];
  readonly id: string;
  /** Вершина `pts` с фасонной деталью рядом с точкой щелчка. */
  readonly joint: number | null;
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
    return { source, object: { kind: 'polyline', data }, products };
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
  /** Подсветить объект (`null` - снять); выбор переживает перестройку. */
  readonly highlight: (selection: IBuildingCalcSelection | null) => void;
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
  /** Сейчас подсвечен объект этой пары. */
  lit: boolean;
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

  const pickOfSelection = (floor: string, calcId: string, cached: ICachedCalc): IMepPick | null => {
    if (selected === null || selected.floorKey !== floor || selected.calcId !== calcId) return null;
    const { kind, id } = selected;
    const list = kind === 'polyline' ? cached.input.polylines : cached.input.elements;
    const index = list.findIndex((item) => item.tender?.object.data.id === id);
    return index < 0 ? null : { kind: kind === 'polyline' ? 'route' : 'element', index };
  };
  const applyHighlight = (): void => {
    for (const [floor, calcs] of live) {
      for (const [calcId, cached] of calcs) {
        const pick = pickOfSelection(floor, calcId, cached);
        if (pick === null && !cached.lit) continue;
        cached.built?.setHighlight(pick);
        cached.lit = pick !== null;
      }
    }
  };

  const drop = (floor: string, cached: ICachedCalc): void => {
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
        spec.floor.base_z_mm,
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
          baseZMm: spec.floor.base_z_mm,
        };
        const built =
          input.polylines.length === 0 && input.elements.length === 0
            ? null
            : buildFloor3dRoutes(
                input.polylines,
                colorsOf(input.layerTokens),
                frame,
                input.elements,
                { shells, clips, contents },
              );
        kept.set(layer.calc_id, {
          layer,
          place,
          theme,
          clips,
          contents,
          input,
          frame,
          built,
          lit: false,
        });
        if (built === null) continue;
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

  return {
    sync,
    find,
    setShells: (mode) => {
      shells = mode;
      for (const [, , cached] of entries()) cached.built?.setShells(mode);
    },
    clipsOverflow: () => entries().some(([, , cached]) => cached.built?.clipsOverflow),
    pickables: () => entries().flatMap(([, , cached]) => cached.built?.pickables ?? []),
    highlight: (selection) => {
      selected = selection;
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
