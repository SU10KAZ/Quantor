'use client';

import { useEffect, useRef, type RefObject } from 'react';
import type * as THREE from 'three';

import type { IBuildingFloorSpec } from '@/lib/cad/building3d-geometry';
import {
  createBuildingCalcCache,
  type IBuildingCalcCache,
  type IBuildingCalcItem,
} from '@/lib/tender/building-calc-layer';

interface ICalcGroupsView {
  setCalcGroups: (groups: ReadonlyMap<string, THREE.Object3D> | null) => void;
}

const NO_ITEMS: readonly IBuildingCalcItem[] = [];

/**
 * Геометрия расчётов TENDER на холсте здания. Вызывать после эффекта, который ставит модель. Группы живут
 * между обновлениями: новая порция данных или галочка достраивает только своё.
 */
export const useCalcGroups = (
  view: RefObject<ICalcGroupsView | null>,
  plan: { readonly floors: readonly IBuildingFloorSpec[] } | null,
  calcItems: readonly IBuildingCalcItem[] = NO_ITEMS,
  theme: string,
): void => {
  const cache = useRef<IBuildingCalcCache | null>(null);

  useEffect(() => {
    // Расчётов нет и не было: слой не создаётся.
    if (cache.current === null && calcItems.length === 0) return;
    cache.current ??= createBuildingCalcCache();
    const groups = cache.current.sync(plan, calcItems, theme);
    view.current?.setCalcGroups(groups.size > 0 ? groups : null);
  }, [view, plan, calcItems, theme]);

  useEffect(
    () => () => {
      cache.current?.dispose();
      cache.current = null;
    },
    [],
  );
};
