'use client';

import type { MeasurementQuantityRead, TakeoffItemQuantityRead } from '@quantor/api-client';
import { useCallback, useEffect, useMemo, useState } from 'react';

import type { TakeoffGeometry } from '@/components/workspace/TakeoffPanel';
import type { ITakeoffAccess } from '@/components/workspace/takeoff-access';
import { env } from '@/lib/env';
import {
  useArchiveTakeoffItem,
  useCreateMeasurement,
  useCreateTakeoffItem,
  useDeleteMeasurement,
  useMeasurements,
  useRenameTakeoffItem,
  useSheetQuantities,
  useTakeoffItems,
  useUpdateMeasurement,
} from '@/lib/queries';
import type { OverlayMeasurement } from '@/lib/viewer/measurement-overlay';
import { ToolController } from '@/lib/viewer/tool-controller';
import type { ToolMode } from '@/lib/viewer/tool-machine';

import { describeTakeoffError } from './takeoff-errors';

interface ISheetTakeoffInput {
  readonly projectId: string;
  readonly sheetId: string | null;
  readonly access: ITakeoffAccess;
  /** Есть право и широкий экран: иначе строки и измерения только читают. */
  readonly canMeasure: boolean;
}

/** Ручной обмер листа: инструменты, строки, измерения и величины от сервера. */
export const useSheetTakeoff = ({ projectId, sheetId, access, canMeasure }: ISheetTakeoffInput) => {
  // Контроллер инструментов — императивный, как камера и черновик масштаба: вершины
  // черновика меняются на каждом движении мыши (ADR-0004).
  const tools = useMemo(() => new ToolController('select'), []);
  useEffect(() => () => tools.dispose(), [tools]);
  useEffect(() => tools.setReadOnly(!canMeasure), [tools, canMeasure]);

  const [activeItemId, setActiveItemId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [toolMode, setToolMode] = useState<ToolMode>('select');
  // Измерение, удаление которого ждёт подтверждения.
  const [deletingId, setDeletingId] = useState<string | null>(null);

  // При выключенном пилоте запросы обмера не отправляются: сервер ответил бы отказом.
  const takeoffItems = useTakeoffItems(access.enabled ? projectId : null);
  const measurements = useMeasurements(access.enabled ? sheetId : null);
  const createItem = useCreateTakeoffItem(projectId);
  const archiveItem = useArchiveTakeoffItem(projectId);
  const renameItem = useRenameTakeoffItem(projectId);
  const createMeasurement = useCreateMeasurement(sheetId ?? '');
  const updateMeasurement = useUpdateMeasurement(sheetId ?? '');
  const removeMeasurement = useDeleteMeasurement(sheetId ?? '');

  // Выгрузка идёт по листу, а не по проекту: сложить измерения разных ревизий значило бы
  // посчитать одни и те же двери дважды (ADR-0019). Пустой лист выгружать незачем.
  const exportHref =
    access.enabled && sheetId && (measurements.data?.length ?? 0) > 0
      ? `${env.apiBaseUrl}/api/v1/sheets/${sheetId}/takeoff-export.csv`
      : null;

  // Мемоизация не косметика: без неё новый массив на каждый рендер пересчитывал бы
  // слой измерений и счётчики строк.
  const items = useMemo(() => takeoffItems.data ?? [], [takeoffItems.data]);
  const activeItem = items.find((row) => row.id === activeItemId) ?? null;

  const overlay = useMemo<OverlayMeasurement[]>(
    () =>
      (measurements.data ?? []).map((row) => ({
        id: row.id,
        geometryType: row.geometry_type,
        points: row.points.map(([x, y]) => ({ x: x ?? 0, y: y ?? 0 })),
        holes: (row.holes ?? []).map((ring) => ring.map(([x, y]) => ({ x: x ?? 0, y: y ?? 0 }))),
        colorKey: items.find((item) => item.id === row.takeoff_item_id)?.color_key ?? 'accent',
      })),
    [measurements.data, items],
  );

  // Сколько измерений у каждой строки на этом листе. Область явная — лист, а не проект:
  // сложить две ревизии значило бы посчитать одни и те же двери дважды (ADR-0019).
  const counts = useMemo(() => {
    const result: Record<string, number> = {};
    for (const row of measurements.data ?? []) {
      result[row.takeoff_item_id] = (result[row.takeoff_item_id] ?? 0) + 1;
    }
    return result;
  }, [measurements.data]);

  // Величины считает сервер: число, посчитанное в браузере, невозможно ни проверить,
  // ни воспроизвести (ADR-0008).
  const quantities = useSheetQuantities(access.enabled ? sheetId : null);
  const quantityByMeasurement = useMemo(() => {
    const map: Record<string, MeasurementQuantityRead> = {};
    for (const row of quantities.data?.measurements ?? []) map[row.measurement_id] = row;
    return map;
  }, [quantities.data]);
  const totalByItem = useMemo(() => {
    const map: Record<string, TakeoffItemQuantityRead> = {};
    for (const row of quantities.data?.totals ?? []) map[row.takeoff_item_id] = row;
    return map;
  }, [quantities.data]);

  // Сохранение завершённой фигуры и правки вершины. Обработчики переустанавливаются на
  // каждый рендер, а контроллер переживает их все.
  useEffect(() => {
    tools.setHandlers({
      onCompleted: (shape) => {
        if (!sheetId) return;
        if (!activeItemId) {
          // Фигура нарисована, а положить её некуда. Молча забыть её нельзя: человек
          // увидел бы, что обмер просто исчез.
          setError('Фигура не сохранена: строка обмера не выбрана.');
          return;
        }
        setError(null);
        createMeasurement.mutate(
          {
            takeoffItemId: activeItemId,
            points: shape.points.map((point) => [point.x, point.y] as const),
          },
          { onError: (failure) => setError(describeTakeoffError(failure)) },
        );
      },
      onVertexDragged: (drag) => {
        const source = (measurements.data ?? []).find((row) => row.id === drag.measurementId);
        if (!source) return;
        setError(null);
        updateMeasurement.mutate(
          {
            measurementId: drag.measurementId,
            points: drag.points.map((point) => [point.x, point.y] as const),
            version: source.version,
          },
          { onError: (failure) => setError(describeTakeoffError(failure)) },
        );
      },
    });
  }, [tools, sheetId, activeItemId, createMeasurement, updateMeasurement, measurements.data]);

  // Выбор измерения живёт в состоянии React, потому что его показывает инспектор.
  // Это одно событие на щелчок, а не поток координат.
  useEffect(() => tools.subscribe((state) => setSelectedId(state.selectedId)), [tools]);

  // Без этого начатая на одном листе ломаная доживала до другого, и Enter сохранял её туда —
  // с координатами первого листа. Найдено живой приёмкой промта 02.
  useEffect(() => {
    tools.resetForSheetChange();
  }, [sheetId, tools]);

  const applyMode = useCallback(
    (mode: ToolMode) => {
      setToolMode(mode);
      tools.send({ type: 'setMode', mode });
    },
    [tools],
  );

  return {
    tools,
    items,
    activeItem,
    activeItemId,
    toolMode,
    error,
    exportHref,
    overlay,
    counts,
    totalByItem,
    quantityByMeasurement,
    selected: (measurements.data ?? []).find((row) => row.id === selectedId) ?? null,
    /** Строка заводится: вторая кнопка завела бы вторую строку. */
    creating: createItem.isPending,
    select: useCallback(() => applyMode('select'), [applyMode]),
    /**
     * Взять инструмент. Он рисует только в строку своего типа (ADR-0019): подходящей строки нет -
     * она заводится сама, имя человек меняет на месте.
     */
    draw: (mode: TakeoffGeometry) => {
      setError(null);
      if (activeItem?.geometry_type === mode) {
        applyMode(toolMode === mode ? 'select' : mode);
        return;
      }
      createItem.mutate(
        { geometryType: mode },
        {
          onSuccess: (created) => {
            setActiveItemId(created.id);
            applyMode(mode);
          },
          onError: (failure) => setError(describeTakeoffError(failure)),
        },
      );
    },
    selectItem: (id: string) => {
      // Начатая фигура ждёт широкого экрана и своей строки: другая строка её стёрла бы.
      if (tools.holdsDraft()) return;
      setActiveItemId(id);
      // Смена строки сбрасывает инструмент: тип новой может не совпасть.
      applyMode('select');
    },
    renameItem: (itemId: string, name: string) => {
      setError(null);
      renameItem.mutate(
        { itemId, name },
        { onError: (failure) => setError(describeTakeoffError(failure)) },
      );
    },
    createItem: (name: string, geometryType: TakeoffGeometry) => {
      setError(null);
      createItem.mutate(
        { name, geometryType },
        {
          onSuccess: (created) => setActiveItemId(created.id),
          onError: (failure) => setError(describeTakeoffError(failure)),
        },
      );
    },
    archiveItem: (id: string) => {
      archiveItem.mutate(id);
      if (id !== activeItemId) return;
      // Вместе со строкой гаснет и инструмент: иначе кнопка осталась бы
      // нажатой, а рисовать было бы некуда.
      setActiveItemId(null);
      applyMode('select');
    },
    deletion: {
      id: deletingId,
      busy: removeMeasurement.isPending,
      ask: setDeletingId,
      cancel: () => setDeletingId(null),
      confirm: () => {
        if (deletingId === null) return;
        setError(null);
        removeMeasurement.mutate(deletingId, {
          onSuccess: () => tools.send({ type: 'selectMeasurement', measurementId: null }),
          onError: (failure) => setError(describeTakeoffError(failure)),
          onSettled: () => setDeletingId(null),
        });
      },
    },
  };
};

export type SheetTakeoff = ReturnType<typeof useSheetTakeoff>;
