import type { CadBuilding3dFloorRead, TenderBuildingLayerRead } from '@quantor/api-client';
import * as THREE from 'three';

import { cleanOutline, MM_IN_M, type IBuildingFloorSpec } from '@/lib/cad/building3d-geometry';
import {
  buildFloor3dRoutes,
  readFloor3dRouteColors,
  type IFloor3dRouteColors,
  type IFloor3dRoutes,
} from '@/lib/cad/floor3d-routes';

import type { ITenderLayerData } from './geometry';
import { placementOf, tenderFloor3dInput } from './floor3d';
import { floorNumberOf, itemsOnFloor } from './item-floors';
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
  ) => ReadonlyMap<string, THREE.Group>;
  readonly dispose: () => void;
}

interface ICachedCalc {
  readonly layer: ITenderLayerData;
  readonly place: string;
  readonly theme: string;
  /** `null` - рисовать нечего: пустой результат тоже помнится. */
  readonly built: IFloor3dRoutes | null;
}

/** Всё, от чего зависит геометрия расчёта на этаже; подписи версии и расчёта на неё не влияют. */
const sameGeometry = (a: ITenderLayerData, b: ITenderLayerData): boolean =>
  a.version_id === b.version_id &&
  a.system === b.system &&
  a.polylines === b.polylines &&
  a.elements === b.elements;

/**
 * Слои расчётов независимы: у каждого свои меши, а фасонина у стыка ищется только в своём слое. Поэтому
 * сборка по одному расчёту даёт ту же картинку, что и сборка этажа целиком.
 */
export const createBuildingCalcCache = (): IBuildingCalcCache => {
  let live = new Map<string, Map<string, ICachedCalc>>();
  const groups = new Map<string, THREE.Group>();

  const drop = (floor: string, cached: ICachedCalc): void => {
    if (cached.built === null) return;
    groups.get(floor)?.remove(cached.built.group);
    cached.built.dispose();
  };

  const sync: IBuildingCalcCache['sync'] = (plan, items, theme) => {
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
        if (known?.place === place && known.theme === theme && sameGeometry(known.layer, layer)) {
          kept.set(layer.calc_id, known);
          continue;
        }
        const input = tenderFloor3dInput(
          [itemsOnFloor(layer, floorNumberOf(spec.floor.label))],
          placement,
        );
        const built =
          input.polylines.length === 0 && input.elements.length === 0
            ? null
            : buildFloor3dRoutes(
                input.polylines,
                colorsOf(input.layerTokens),
                // `toScenePoint`: u = (x - cx) / 1000, h = (z - cz) / 1000, Z сцены = -(y - cy) / 1000.
                {
                  center: { x: -shift.u * MM_IN_M, y: -shift.v * MM_IN_M, z: -shift.h * MM_IN_M },
                  baseZMm: spec.floor.base_z_mm,
                },
                input.elements,
              );
        kept.set(layer.calc_id, { layer, place, theme, built });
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
    return new Map(groups);
  };

  return { sync, dispose: () => void sync(null, [], '') };
};
