'use client';

import { useEffect, useRef, type RefObject } from 'react';
import type * as THREE from 'three';

import type { IBuildingFloorSpec } from '@/lib/cad/building3d-geometry';
import type { ShellMode } from '@/lib/cad/floor3d-product-materials';
import {
  createBuildingCalcCache,
  type IBuildingCalcCache,
  type IBuildingCalcItem,
  type IBuildingCalcSelection,
} from '@/lib/tender/building-calc-layer';

interface ICalcGroupsView {
  setCalcGroups: (groups: ReadonlyMap<string, THREE.Object3D> | null) => void;
  /** Изменить материалы или тела расчётов: вид «рентгена» снимается и возвращается вокруг правки. */
  updateCalc?: (change: () => void) => void;
  /** Выбор объекта сменился: по габариту ставится точка вращения. */
  setPivotObject?: (box: THREE.Box3 | null) => void;
}

export interface ICalcGroupsOptions {
  /** Сюда кладётся кэш: по нему холст ищет объект под щелчком. */
  readonly cache?: RefObject<IBuildingCalcCache | null>;
  /** `ghost` - трубы, крышки и короба полупрозрачны. */
  readonly shells?: ShellMode;
  /** Этаж с мелкими креплениями (выбранный). */
  readonly clipFloor?: string | null;
  readonly selection?: IBuildingCalcSelection | null;
  /** Расчёты с догруженными этажами выбранной линии: только для связности, не рисуются. */
  readonly lineItems?: readonly IBuildingCalcItem[] | null;
  /** Содержимое труб и коробов на всех этажах. */
  readonly allContents?: boolean;
  /** После каждой сборки: не построены ли крепления из-за предела. */
  readonly onClipsOverflow?: (overflow: boolean) => void;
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
  {
    cache: shared,
    shells = 'solid',
    clipFloor = null,
    selection = null,
    lineItems = null,
    allContents = false,
    onClipsOverflow,
  }: ICalcGroupsOptions = {},
): void => {
  const own = useRef<IBuildingCalcCache | null>(null);
  const cache = shared ?? own;
  const current = useRef({ shells, selection, lineItems, onClipsOverflow });
  useEffect(() => {
    current.current = { shells, selection, lineItems, onClipsOverflow };
  });

  useEffect(() => {
    // Расчётов нет и не было: слой не создаётся.
    if (cache.current === null && calcItems.length === 0) return;
    cache.current ??= createBuildingCalcCache();
    const built = cache.current;
    const applyShells = (): void => built.setShells(current.current.shells);
    if (view.current?.updateCalc) view.current.updateCalc(applyShells);
    else applyShells();
    built.highlight(current.current.selection, current.current.lineItems);
    const groups = built.sync(plan, calcItems, theme, clipFloor, allContents);
    view.current?.setCalcGroups(groups.size > 0 ? groups : null);
    current.current.onClipsOverflow?.(built.clipsOverflow());
  }, [view, cache, plan, calcItems, theme, clipFloor, allContents]);

  useEffect(() => {
    view.current?.updateCalc?.(() => cache.current?.setShells(shells));
  }, [view, cache, shells]);

  useEffect(() => {
    view.current?.updateCalc?.(() =>
      cache.current?.highlight(selection, current.current.lineItems),
    );
    view.current?.setPivotObject?.(cache.current?.highlightBox() ?? null);
  }, [view, cache, selection]);

  // Догрузились этажи линии: только подсветка, точку вращения не трогаем.
  useEffect(() => {
    view.current?.updateCalc?.(() =>
      cache.current?.highlight(current.current.selection, lineItems),
    );
  }, [view, cache, lineItems]);

  useEffect(
    () => () => {
      cache.current?.dispose();
      cache.current = null;
    },
    [cache],
  );
};
