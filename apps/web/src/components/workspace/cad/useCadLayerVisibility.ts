'use client';

import { useMemo, useState } from 'react';

import {
  EXTRA_CATEGORIES,
  MONOLITH_CATEGORIES,
  hiddenCategoriesOf,
  isMonolithLayer,
  type CadExtraCategory,
  type CadLayerCategory,
} from '@/lib/cad/layer-categories';

/**
 * Ключ браузерного хранилища скрытых слоёв листа: ревизия документа и страница, не задание, -
 * новое преобразование того же листа не сбрасывает выбор (хранятся имена слоёв).
 */
export const layerVisibilityKey = (revisionId: string, pageIndex: number): string =>
  `quantor.cad.layers-hidden.v2:${revisionId}:${pageIndex}`;

/** Прежний ключ v1 (по заданию): читается один раз для переноса в v2, не пишется. */
export const legacyLayerVisibilityKey = (jobId: string, pageIndex: number): string =>
  `quantor.cad.layers-hidden.v1:${jobId}:${pageIndex}`;

interface IHidden {
  /** Имена скрытых слоёв DXF (не индексы: индексы зависят от вида). */
  readonly layers: readonly string[];
  /** Скрытые строки без слоя DXF: «Монолит - …» и «Плита». Прежнее `lintel` при чтении отбрасывается. */
  readonly extra: readonly CadExtraCategory[];
}

interface IStored extends IHidden {
  /** Контуры скрыты все разом: что было скрыто до этого - к тому и вернёмся. */
  readonly before?: IHidden;
}

const EMPTY: IStored = { layers: [], extra: [] };

const parseHidden = (value: object): IHidden => {
  const { layers, extra } = value as { layers?: unknown; extra?: unknown };
  const names = Array.isArray(layers)
    ? layers.filter((item): item is string => typeof item === 'string')
    : [];
  // Прежний слой `02_МОНОЛИТ…` в скрытых - теперь скрыты обе монолитные строки.
  const legacyMonolith = names.some(isMonolithLayer);
  const stored = Array.isArray(extra) ? extra : [];
  return {
    layers: names.filter((name) => !isMonolithLayer(name)),
    extra: EXTRA_CATEGORIES.filter(
      (category) =>
        stored.includes(category) || (legacyMonolith && MONOLITH_CATEGORIES.includes(category)),
    ),
  };
};

/** Разбор записи; `null` - записи нет. Битый JSON и чужой формат - ничего не скрыто. */
const parseStored = (raw: string | null): IStored | null => {
  if (raw === null) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== 'object' || parsed === null) return EMPTY;
    const { before } = parsed as { before?: unknown };
    return typeof before === 'object' && before !== null
      ? { ...parseHidden(parsed), before: parseHidden(before) }
      : parseHidden(parsed);
  } catch {
    return EMPTY;
  }
};

/**
 * Чтение с защитой: хранилища нет, JSON битый или формат чужой - ничего не скрыто. Записи v2 нет,
 * а есть `legacyKey` (v1 по заданию) - берётся она и разово переписывается в v2.
 */
export const readLayerVisibility = (
  key: string | null,
  legacyKey: string | null = null,
): IStored => {
  if (key === null) return EMPTY;
  try {
    const current = parseStored(window.localStorage.getItem(key));
    if (current !== null) return current;
    if (legacyKey === null) return EMPTY;
    const legacy = parseStored(window.localStorage.getItem(legacyKey));
    if (legacy === null) return EMPTY;
    writeLayerVisibility(key, legacy);
    return legacy;
  } catch {
    return EMPTY;
  }
};

/** Запись; хранилище недоступно - выбор живёт до перезагрузки. */
export const writeLayerVisibility = (key: string | null, value: IStored): void => {
  if (key === null) return;
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // хранилище недоступно (приватный режим, квота) - выбор остаётся в состоянии
  }
};

export interface ICadLayerVisibility {
  /** Индексы скрытых слоёв DXF в текущем `layerNames`. */
  readonly hiddenLayers: ReadonlySet<number>;
  /** Скрытые категории конструкций: из слоёв DXF и строк без слоя («Монолит», «Плита»). */
  readonly hiddenCategories: ReadonlySet<CadLayerCategory>;
  /** Имена скрытых слоёв DXF: по ним скрываются конструкции с этими слоями-источниками. */
  readonly hiddenLayerNames: ReadonlySet<string>;
  readonly toggleLayer: (index: number) => void;
  readonly setLayersHidden: (indices: readonly number[], hidden: boolean) => void;
  /**
   * Скрыть или показать слои по именам: для слоёв вне списка DXF - расчёты TENDER (`tender:<calc_id>`),
   * у них нет индекса в `layerNames`. Отсутствие записи - слой показан.
   */
  readonly setNamesHidden: (names: readonly string[], hidden: boolean) => void;
  readonly setExtraHidden: (category: CadExtraCategory, hidden: boolean) => void;
  /** Скрыть все контуры листа разом, с монолитом и плитой, или вернуть вид, что был до этого. */
  readonly setContoursVisible: (visible: boolean) => void;
  /** Строки без слоя DXF вкладки «Слои»: показаны ли и как переключить. */
  readonly categories: {
    readonly monolithVertical: boolean;
    readonly monolithColumn: boolean;
    readonly slab: boolean;
    readonly onChange: (category: CadExtraCategory, visible: boolean) => void;
  };
}

/**
 * Видимость слоёв листа - один источник правды для плана и 3D. Скрытые слои хранятся по именам,
 * не сбрасываются при смене вида и режима «план/3D» и переживают перезагрузку (localStorage по
 * листу и странице). `legacyKey` - ключ v1 по заданию для разового переноса. `storageKey = null` - вида нет, ничего не скрыто и не пишется.
 */
export const useCadLayerVisibility = (
  storageKey: string | null,
  layerNames: readonly string[],
  legacyKey: string | null = null,
): ICadLayerVisibility => {
  const [state, setState] = useState<{ key: string | null; value: IStored }>(() => ({
    key: storageKey,
    value: readLayerVisibility(storageKey, legacyKey),
  }));
  // Лист другой - читаем его выбор из хранилища.
  let current = state.value;
  if (state.key !== storageKey) {
    current = readLayerVisibility(storageKey, legacyKey);
    setState({ key: storageKey, value: current });
  }

  const commit = (next: IStored) => {
    setState({ key: storageKey, value: next });
    writeLayerVisibility(storageKey, next);
  };

  const hiddenNames = useMemo(() => new Set(current.layers), [current.layers]);
  const hiddenExtra = useMemo(() => new Set(current.extra), [current.extra]);

  const hiddenLayers = useMemo<ReadonlySet<number>>(
    () => new Set(layerNames.flatMap((name, index) => (hiddenNames.has(name) ? [index] : []))),
    [layerNames, hiddenNames],
  );
  const hiddenCategories = useMemo(
    () => hiddenCategoriesOf(layerNames, hiddenNames, hiddenExtra),
    [layerNames, hiddenNames, hiddenExtra],
  );

  const setLayersHidden = (indices: readonly number[], hidden: boolean) => {
    const names = new Set(current.layers);
    for (const index of indices) {
      const name = layerNames[index];
      if (name === undefined) continue;
      if (hidden) names.add(name);
      else names.delete(name);
    }
    commit({ layers: [...names], extra: current.extra });
  };

  const setNamesHidden = (names: readonly string[], hidden: boolean) => {
    const next = new Set(current.layers);
    for (const name of names) {
      if (hidden) next.add(name);
      else next.delete(name);
    }
    commit({ layers: [...next], extra: current.extra });
  };

  const setExtraHidden = (category: CadExtraCategory, hidden: boolean) => {
    const extra = new Set(current.extra);
    if (hidden) extra.add(category);
    else extra.delete(category);
    commit({ layers: current.layers, extra: [...extra] });
  };

  const setContoursVisible = (visible: boolean) => {
    // Слои расчётов TENDER в списке DXF не стоят: общий переключатель их не касается.
    const onSheet = new Set(layerNames);
    const others = current.layers.filter((name) => !onSheet.has(name));
    if (!visible) {
      commit({
        // Монолит скрывают его строки, а не слой: слой у стен и колонн один.
        layers: [...others, ...layerNames.filter((name) => !isMonolithLayer(name))],
        extra: EXTRA_CATEGORIES,
        before: { layers: current.layers, extra: current.extra },
      });
      return;
    }
    const before = current.before ?? EMPTY;
    commit({
      layers: [...others, ...before.layers.filter((name) => onSheet.has(name))],
      extra: before.extra,
    });
  };

  return {
    hiddenLayers,
    hiddenCategories,
    hiddenLayerNames: hiddenNames,
    toggleLayer: (index) => setLayersHidden([index], !hiddenLayers.has(index)),
    setLayersHidden,
    setNamesHidden,
    setExtraHidden,
    setContoursVisible,
    categories: {
      monolithVertical: !hiddenExtra.has('monolith_vertical'),
      monolithColumn: !hiddenExtra.has('monolith_column'),
      slab: !hiddenExtra.has('slab'),
      onChange: (category, visible) => setExtraHidden(category, !visible),
    },
  };
};
