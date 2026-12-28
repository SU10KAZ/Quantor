'use client';

import { useEffect, useMemo, useState } from 'react';

import type { ScaleUnit } from '@/components/workspace/ScaleDialog';
import { useCreateCalibration, useScaleCalibrations } from '@/lib/queries';
import type { NormalizedPoint } from '@/lib/viewer/coordinates';
import { ScaleDraft, type ScaleDraftPhase } from '@/lib/viewer/scale-draft';
import { useWorkspaceStore } from '@/store/workspace';

import { describeScaleError } from './takeoff-errors';

interface IScaleCalibrationInput {
  readonly sheetId: string | null;
  /** Пилот обмера включён: без него калибровки не читаются. */
  readonly enabled: boolean;
  /** Инструмент «Масштаб» действительно в руке: Esc относится к нему. */
  readonly active: boolean;
  /** Размер страницы у отрисовщика. */
  readonly geometry: { readonly width: number; readonly height: number } | null;
}

/** Калибровка масштаба листа: черновик из двух точек, сохранение и действующая калибровка. */
export const useScaleCalibration = ({
  sheetId,
  enabled,
  active,
  geometry,
}: IScaleCalibrationInput) => {
  const setTool = useWorkspaceStore((state) => state.setTool);
  // Черновик — императивный контроллер вне состояния React: точка под курсором меняется
  // на каждом движении мыши, и перерисовывать ей всю рабочую область нельзя.
  const draft = useMemo(() => new ScaleDraft(), []);
  useEffect(() => () => draft.dispose(), [draft]);

  const [error, setError] = useState<string | null>(null);
  // В состояние React попадает только фаза и готовые точки — то есть два события на всю
  // калибровку, а не поток координат.
  const [phase, setPhase] = useState<ScaleDraftPhase>('idle');
  const [points, setPoints] = useState<{ a: NormalizedPoint; b: NormalizedPoint } | null>(null);

  useEffect(() => {
    const seen = { phase: draft.getState().phase };
    return draft.subscribe((state) => {
      if (state.phase === seen.phase) return;
      seen.phase = state.phase;
      setPhase(state.phase);
      setPoints(state.a && state.b ? { a: state.a, b: state.b } : null);
      // Черновик сброшен — прежняя ошибка больше ни к чему не относится.
      if (state.phase === 'idle') setError(null);
    });
  }, [draft]);

  const list = useScaleCalibrations(enabled ? sheetId : null);
  const create = useCreateCalibration();

  // Предпросмотр считается по геометрии из отрисовщика: она совпадает с канонической
  // серверной (ADR-0016), а сохранённый коэффициент всё равно приходит от сервера.
  const page = useMemo(
    () => (geometry ? { displayWidthPt: geometry.width, displayHeightPt: geometry.height } : null),
    [geometry],
  );

  // Esc отменяет черновик, не обращаясь к серверу.
  useEffect(() => {
    if (!active) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      draft.cancel();
      setError(null);
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [active, draft]);

  // Смена листа обнуляет черновик: точки нормализованы к своему листу и на чужом
  // означали бы совсем другое место. Отмена императивная — состояние обновит подписка.
  useEffect(() => {
    draft.cancel();
  }, [sheetId, draft]);

  const cancel = () => {
    draft.cancel();
    setError(null);
  };

  return {
    draft,
    /** Две точки поставлены: пора спросить расстояние. */
    points: phase === 'complete' ? points : null,
    page,
    error,
    pending: create.isPending,
    calibrations: list.data ?? [],
    current: list.data?.find((item) => item.is_default) ?? null,
    cancel,
    /** Взять инструмент «Масштаб» или убрать его. */
    toggle: () => {
      cancel();
      setTool(active ? 'pointer' : 'scale');
    },
    save: (value: string, unit: ScaleUnit) => {
      if (!points || !sheetId) return;
      setError(null);
      create.mutate(
        {
          sheetId,
          pointA: [points.a.x, points.a.y],
          pointB: [points.b.x, points.b.y],
          knownDistance: value,
          unit,
        },
        {
          onSuccess: () => {
            draft.cancel();
            setTool('pointer');
          },
          onError: (failure) => setError(describeScaleError(failure)),
        },
      );
    },
  };
};

export type SheetCalibration = ReturnType<typeof useScaleCalibration>;
