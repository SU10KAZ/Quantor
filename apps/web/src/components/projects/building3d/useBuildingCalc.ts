'use client';

import type {
  CadBuilding3dFloorRead,
  TenderBuildingLayerRead,
  TenderCalcViewRead,
} from '@quantor/api-client';
import { useQueries } from '@tanstack/react-query';
import { useCallback, useMemo, useState } from 'react';

import { floorKey } from '@/lib/cad/building3d-geometry';
import {
  floorViewKey,
  floorsOfLayer,
  type IBuildingCalcItem,
} from '@/lib/tender/building-calc-layer';
import {
  tenderGeometryQuery,
  useTenderBuildingLayers,
  useTenderExchangeEnabled,
} from '@/lib/tender/layers';

/** Расчёт в панели просмотрщика: версия, этажи, на которых у неё есть геометрия, и состояние загрузки. */
export interface IBuildingCalcRow {
  readonly layer: TenderBuildingLayerRead;
  /** Этажей текущего здания, на которых у расчёта есть геометрия. */
  readonly floors: number;
  readonly selected: boolean;
  /** Загружено видов / всего (только у включённого расчёта). */
  readonly loaded: number;
  readonly failed: number;
}

export interface IBuildingCalc {
  /** Слой «Расчёты» доступен: флаг открыт и есть расчёты с геометрией на этажах здания. */
  readonly available: boolean;
  /** Список расчётов получен: пустой список уже не загрузка. */
  readonly loaded: boolean;
  readonly rows: readonly IBuildingCalcRow[];
  readonly onToggle: (calcId: string, selected: boolean) => void;
  /** Геометрия включённых расчётов по этажам для холста; пока ничего не загружено - пусто. */
  readonly items: readonly IBuildingCalcItem[];
  /** Этажи, где геометрия включённых расчётов ещё не загружена. */
  readonly pendingFloors: ReadonlySet<string>;
}

interface IWanted {
  readonly layer: TenderBuildingLayerRead;
  readonly floor: CadBuilding3dFloorRead;
}

const NO_FLOORS: readonly CadBuilding3dFloorRead[] = [];
const NONE = (): boolean => false;

/** Данные и сбои по ключу запроса (`geometryKey`). */
interface ICombinedGeometry {
  readonly data: Readonly<Record<string, TenderCalcViewRead | undefined>>;
  readonly failed: Readonly<Record<string, boolean>>;
}

const geometryKey = ({ layer, floor }: IWanted): string =>
  `${layer.version_id}:${floorViewKey(floor)}`;

/**
 * Свод результатов запросов - по ключу, а не по порядку. TanStack Query сравнивает свод с прежним по
 * местам: в списке галочка сдвигала бы соседей, и он возвращал бы копии их геометрии вместо прежних
 * объектов - сцена строилась бы заново. Без смены данных свод остаётся прежним, наведение мыши его не меняет.
 */
export const combineGeometry = (
  keys: readonly string[],
  results: readonly { readonly data: TenderCalcViewRead | undefined; readonly isError: boolean }[],
): ICombinedGeometry => {
  const data: Record<string, TenderCalcViewRead | undefined> = {};
  const failed: Record<string, boolean> = {};
  results.forEach((result, index) => {
    const key = keys[index];
    if (key === undefined) return;
    data[key] = result.data;
    failed[key] = result.isError;
  });
  return { data, failed };
};

/**
 * Слой «Расчёты» в просмотрщике объекта: список расчётов проекта с геометрией на этажах здания,
 * переключатель и ленивая загрузка видов - только включённых расчётов и только этажей здания; одновременно
 * не больше 6 запросов (`GEOMETRY_CONCURRENCY`). По умолчанию все расчёты выключены; вкладка «ВИС» передаёт
 * свой набор включённых (`initiallyOn`), и выбор человека важнее него.
 */
export const useBuildingCalc = (
  projectId: string,
  floors: readonly CadBuilding3dFloorRead[] = NO_FLOORS,
  initiallyOn: (layer: TenderBuildingLayerRead) => boolean = NONE,
): IBuildingCalc => {
  const enabled = useTenderExchangeEnabled();
  const layersQuery = useTenderBuildingLayers(projectId);
  /** Только то, что переключил человек: остальное - по `initiallyOn`. */
  const [chosen, setChosen] = useState<ReadonlyMap<string, boolean>>(new Map());

  const rows = useMemo(
    () =>
      (layersQuery.data?.layers ?? []).flatMap((layer) => {
        const count = floorsOfLayer(layer, floors).length;
        return count > 0 ? [{ layer, count }] : [];
      }),
    [layersQuery.data, floors],
  );

  const selected = useMemo<ReadonlySet<string>>(
    () =>
      new Set(
        rows
          .filter(({ layer }) => chosen.get(layer.calc_id) ?? initiallyOn(layer))
          .map(({ layer }) => layer.calc_id),
      ),
    [rows, chosen, initiallyOn],
  );

  const wanted = useMemo<IWanted[]>(
    () =>
      rows
        .filter((row) => selected.has(row.layer.calc_id))
        .flatMap((row) =>
          floorsOfLayer(row.layer, floors).map((floor) => ({ layer: row.layer, floor })),
        ),
    [rows, selected, floors],
  );

  const keys = useMemo(() => wanted.map(geometryKey), [wanted]);
  const combine = useCallback(
    (results: Parameters<typeof combineGeometry>[1]) => combineGeometry(keys, results),
    [keys],
  );
  const loaded = useQueries({
    queries: wanted.map(({ layer, floor }) => ({
      ...tenderGeometryQuery({
        projectId,
        versionId: layer.version_id,
        revisionId: floor.revision_id,
        pageIndex: floor.page_index,
        view: floor.view,
      }),
      enabled,
    })),
    combine,
  });

  const items = useMemo<IBuildingCalcItem[]>(
    () =>
      wanted.flatMap(({ layer, floor }) => {
        const data = loaded.data[geometryKey({ layer, floor })];
        if (data === undefined) return [];
        return [
          {
            floorKey: floorKey(floor),
            layer: {
              calc_id: layer.calc_id,
              version_id: layer.version_id,
              title: layer.title,
              number: layer.number,
              label: layer.label,
              system: layer.system,
              discipline: layer.discipline,
              base_stale: data.base_stale,
              polylines: data.polylines,
              elements: data.elements,
              products: data.products,
              ceilings: data.ceilings,
            },
          },
        ];
      }),
    [wanted, loaded.data],
  );

  const pendingFloors = useMemo<ReadonlySet<string>>(
    () =>
      new Set(
        wanted
          .filter((item) => loaded.data[geometryKey(item)] === undefined)
          .map(({ floor }) => floorKey(floor)),
      ),
    [wanted, loaded.data],
  );

  const state = useMemo<IBuildingCalcRow[]>(
    () =>
      rows.map(({ layer, count }) => {
        const mine = wanted.filter((item) => item.layer.calc_id === layer.calc_id).map(geometryKey);
        return {
          layer,
          floors: count,
          selected: selected.has(layer.calc_id),
          loaded: mine.filter((key) => loaded.data[key] !== undefined).length,
          failed: mine.filter((key) => loaded.failed[key] === true).length,
        };
      }),
    [rows, wanted, loaded, selected],
  );

  return {
    available: enabled && rows.length > 0,
    loaded: layersQuery.isSuccess,
    rows: state,
    onToggle: (calcId, on) => setChosen((current) => new Map(current).set(calcId, on)),
    items,
    pendingFloors,
  };
};
