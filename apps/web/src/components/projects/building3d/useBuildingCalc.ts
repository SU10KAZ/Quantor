'use client';

import type {
  CadBuilding3dFloorRead,
  CalcPolyline,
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
  type IBuildingCalcSelection,
} from '@/lib/tender/building-calc-layer';
import { calcPiecesOf, lineKeyOf, partialOf, type CalcPartial } from '@/lib/tender/calc-line';
import { floorNumberOf } from '@/lib/tender/item-floors';
import {
  tenderGeometryQuery,
  useTenderBuildingLayers,
  useTenderExchangeEnabled,
} from '@/lib/tender/layers';
import { nextFloors, storeyOf } from '@/lib/tender/line-floors';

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

const storeyField = (floor: CadBuilding3dFloorRead): Pick<IBuildingCalcItem, 'storey'> => {
  const storey = storeyOf(floor);
  return storey ? { storey } : {};
};

/** Геометрия расчёта на этаже из загруженного вида. */
const calcItemOf = (
  { layer, floor }: IWanted,
  data: TenderCalcViewRead,
  partial: CalcPartial | undefined,
): IBuildingCalcItem => ({
  floorKey: floorKey(floor),
  floor: floorNumberOf(floor.label),
  partial,
  ...storeyField(floor),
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
});

/** Запрос геометрии вида этажа. */
const geometryQueryOf = (projectId: string, { layer, floor }: IWanted) =>
  tenderGeometryQuery({
    projectId,
    versionId: layer.version_id,
    revisionId: floor.revision_id,
    pageIndex: floor.page_index,
    view: floor.view,
  });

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
    queries: wanted.map((item) => ({ ...geometryQueryOf(projectId, item), enabled })),
    combine,
  });

  const items = useMemo<IBuildingCalcItem[]>(() => {
    const incomplete = new Set(
      wanted
        .filter((item) => loaded.data[geometryKey(item)] === undefined)
        .map(({ layer }) => layer.calc_id),
    );
    const shown = new Set(floors.map(floorViewKey));
    return wanted.flatMap((item) => {
      const data = loaded.data[geometryKey(item)];
      if (data === undefined) return [];
      const { layer } = item;
      const partial = partialOf(layer.view_keys, shown, incomplete.has(layer.calc_id));
      return [calcItemOf(item, data, partial)];
    });
  }, [wanted, loaded.data, floors]);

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

export interface ICalcLine {
  /** Расчёты для карточки: загруженные и догруженные этажи выбранной линии. */
  readonly items: readonly IBuildingCalcItem[];
  /** То же для подсветки; `null` - догружать нечего, хватает построенного. */
  readonly linkItems: readonly IBuildingCalcItem[] | null;
}

/** Выбранная линия: расчёт, кусок и ключ, по которому догрузка начинается заново. */
interface ILinePick {
  readonly id: string;
  readonly layer: TenderBuildingLayerRead;
  readonly floorKey: string;
  readonly piece: CalcPolyline;
}

const NO_ASKED: ReadonlySet<string> = new Set();

/**
 * Этажи выбранной линии вне открытого корпуса: догружаются виды только её расчёта, только по выбору и
 * цепочкой - соседние с этажами, куда линия уже дошла. Без отрисовки. `shown` - этажи открытого
 * корпуса, `all` - всего здания.
 */
export const useCalcLine = (
  projectId: string,
  shown: readonly CadBuilding3dFloorRead[],
  all: readonly CadBuilding3dFloorRead[] | undefined,
  calc: Pick<IBuildingCalc, 'items' | 'rows'>,
  pick: IBuildingCalcSelection | null,
): ICalcLine => {
  const enabled = useTenderExchangeEnabled();

  const line = useMemo<ILinePick | undefined>(() => {
    if (pick?.kind !== 'polyline') return undefined;
    const piece = calc.items
      .find((item) => item.floorKey === pick.floorKey && item.layer.calc_id === pick.calcId)
      ?.layer.polylines.find((item) => item.id === pick.id);
    if (piece === undefined || lineKeyOf(piece) === null) return undefined;
    const layer = calc.rows.find((row) => row.layer.calc_id === pick.calcId)?.layer;
    const id = `${pick.calcId}|${pick.floorKey}|${pick.id}`;
    return layer && { id, layer, floorKey: pick.floorKey, piece };
  }, [calc.items, calc.rows, pick]);

  const layerFloors = useMemo(
    () => (line ? floorsOfLayer(line.layer, all ?? NO_FLOORS) : NO_FLOORS),
    [line, all],
  );
  const here = useMemo(() => new Set(shown.map(floorKey)), [shown]);

  const [asked, setAsked] = useState<{ id: string; floors: ReadonlySet<string> }>({
    id: '',
    floors: NO_ASKED,
  });
  const own = asked.id === line?.id ? asked.floors : NO_ASKED;
  const missing = useMemo<IWanted[]>(
    () =>
      line === undefined
        ? []
        : layerFloors
            .filter((floor) => own.has(floorKey(floor)))
            .map((floor) => ({ layer: line.layer, floor })),
    [line, layerFloors, own],
  );

  const keys = useMemo(() => missing.map(geometryKey), [missing]);
  const combine = useCallback(
    (results: Parameters<typeof combineGeometry>[1]) => combineGeometry(keys, results),
    [keys],
  );
  const loaded = useQueries({
    queries: missing.map((item) => ({ ...geometryQueryOf(projectId, item), enabled })),
    combine,
  });

  /** Есть этажи расчёта вне открытого корпуса - иначе добавлять нечего. */
  const beyond = layerFloors.some((floor) => !here.has(floorKey(floor)));
  const loading = calc.items.some(
    (item) => item.layer.calc_id === line?.layer.calc_id && item.partial === 'loading',
  );

  // Расчёты открытого корпуса с догруженными этажами и этажи, куда линия идёт дальше.
  const reach = useMemo(() => {
    if (line === undefined || !beyond) return null;
    const extra = missing.flatMap((item) => {
      const data = loaded.data[geometryKey(item)];
      return data === undefined ? [] : [calcItemOf(item, data, undefined)];
    });
    const items = [...calc.items, ...extra];
    const pieces = calcPiecesOf(items, line.layer.calc_id, line.floorKey, line.piece);
    const taken = new Set([...here, ...own]);
    const next = nextFloors(layerFloors, new Set(pieces?.keys()), taken);
    return { items, next: next.map(floorKey) };
  }, [line, beyond, missing, loaded.data, calc.items, here, own, layerFloors]);

  // Подстройка во время рендера: каждый раз берутся только новые этажи, поэтому сходится.
  if (line !== undefined && reach !== null && !loading && reach.next.length > 0) {
    setAsked({ id: line.id, floors: new Set([...own, ...reach.next]) });
  }

  return useMemo<ICalcLine>(() => {
    if (line === undefined || reach === null) return { items: calc.items, linkItems: null };
    const waiting =
      reach.next.length > 0 ||
      missing.some((item) => {
        const key = geometryKey(item);
        return loaded.data[key] === undefined && loaded.failed[key] !== true;
      });
    const failed = missing.some((item) => loaded.failed[geometryKey(item)] === true);
    // Виды без этажа в здании взять неоткуда: о них карточка предупреждает.
    const known = new Set((all ?? NO_FLOORS).map(floorViewKey));
    const partial = loading
      ? 'loading'
      : waiting
        ? 'pending'
        : failed
          ? 'hidden'
          : partialOf(line.layer.view_keys, known, false);
    const items = reach.items.map((item) =>
      item.layer.calc_id === line.layer.calc_id ? { ...item, partial } : item,
    );
    // Подсветка меняется один раз, когда цепочка собрана.
    return { items, linkItems: waiting ? null : items };
  }, [calc.items, line, reach, missing, loaded, loading, all]);
};
