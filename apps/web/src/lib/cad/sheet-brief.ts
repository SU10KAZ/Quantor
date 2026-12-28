import type { CadConstructionsRead, CadMonolithSheetRead } from '@quantor/api-client';

import { SHEET_STATUS, type ISheetStatus } from '@/lib/sheet-status';

import { isFloorSlab, isMonolith, type ConstructionKind } from './construction-labels';
import { constructionName, fixedNumber, metres } from './construction-formula';
import { groupIds } from './constructions';
import { categoryOfLayer, isMonolithLayer, type CadExtraCategory } from './layer-categories';
import { layerColorTokens, MASONRY_COLOR_TOKEN, MONOLITH_COLOR_TOKEN } from './layer-colors';
import { groupLayers } from './layer-groups';
import { sumWithLintels } from './sheet-summary';
import { formatNumber } from './view-format';

/**
 * Строки карточки «На этом листе»: вид, количество движка и слой, который строка скрывает.
 *
 * Видимость - то же состояние, что у вкладки «Слои», а оно хранит слои DXF, не толщины. Кладка
 * 200 и 250 мм часто лежит на одном слое: такие толщины стоят в одной строке с одним глазом,
 * иначе он скрывал бы и соседнюю, не сказав об этом.
 */

export type BriefVisibility = 'shown' | 'hidden' | 'mixed';

export interface IBriefToggle {
  readonly visibility: BriefVisibility;
  readonly onChange: (visible: boolean) => void;
  readonly disabled?: boolean;
}

export interface IBriefLine {
  readonly key: string;
  readonly label: string;
  readonly value: string;
}

export interface IBriefRow {
  readonly key: string;
  /** Цвет CSS - тот же, что на чертеже и в 3D; `null` - без значка. */
  readonly color: string | null;
  readonly label: string;
  /** Имя для программы чтения: «кладка 200, 250 мм». */
  readonly name: string;
  readonly value: string | null;
  /** Состав строки, когда в ней несколько толщин. */
  readonly lines: readonly IBriefLine[];
  /** `null` - скрыть нечего: слоя на чертеже нет. */
  readonly toggle: IBriefToggle | null;
}

/** Слои листа в том виде, в каком их отдаёт вкладка «Слои». */
export interface IBriefLayers {
  /** Открыт только 3D: слои без своей категории там не рисуются, скрывать нечего. */
  readonly only3d?: boolean;
  readonly layers: readonly string[];
  readonly visibleLayers: ReadonlySet<number>;
  readonly onSetLayersHidden: (indices: readonly number[], hidden: boolean) => void;
  /** Все контуры разом: повторное нажатие возвращает вид, что был до скрытия. */
  readonly onContoursVisible?: (visible: boolean) => void;
  readonly categories?: {
    readonly monolithVertical: boolean;
    readonly monolithColumn: boolean;
    readonly slab: boolean;
    readonly onChange: (category: CadExtraCategory, visible: boolean) => void;
  } | null;
}

/** Монолит считают по КР: на листе АР число движка - только для сверки, итогом его не показываем. */
const BY_KR = 'по КР';

const layerToggle = (
  layers: IBriefLayers | null,
  indices: readonly number[],
): IBriefToggle | null => {
  if (layers === null || indices.length === 0) return null;
  const shown = indices.filter((index) => layers.visibleLayers.has(index)).length;
  return {
    visibility: shown === 0 ? 'hidden' : shown === indices.length ? 'shown' : 'mixed',
    onChange: (visible) => layers.onSetLayersHidden(indices, !visible),
  };
};

const lowerFirst = (text: string): string => text.charAt(0).toLowerCase() + text.slice(1);

/** Один знак столбиком; мелочь - точнее, чтобы посчитанное не выглядело нулём. */
const amountText = (amount: number, unit: string): string =>
  `${fixedNumber(amount, amount >= 1 || amount === 0 ? 1 : amount >= 0.1 ? 2 : 3)} ${unit}`;

const pieces = (count: number): string => `${formatNumber(count, 0)} шт.`;

interface IWallItem {
  readonly key: string;
  /** Подпись отдельной строкой: «Кладка 200 мм». */
  readonly label: string;
  /** Подпись внутри общей строки: «200 мм». */
  readonly short: string;
  readonly amount: number | null;
  readonly value: string;
  readonly layers: ReadonlySet<number>;
}

/**
 * Толщины вида, как в «Итоге листа»: объём кладки - вместе с перемычками той же толщины.
 * Следом конструкции, оставшиеся без расчёта: они на чертеже есть, в сумме их нет.
 */
const wallItems = (
  data: CadConstructionsRead,
  kind: 'masonry' | 'frame_partition',
  layerIndex: ReadonlyMap<string, number>,
): IWallItem[] => {
  const unit = kind === 'frame_partition' ? 'м²' : 'м³';
  const byId = new Map(data.constructions.map((item) => [item.id, item]));
  const layersOf = (ids: readonly string[]): Set<number> => {
    const found = new Set<number>();
    for (const id of ids)
      for (const name of byId.get(id)?.source_layers ?? []) {
        const index = layerIndex.get(name);
        if (index !== undefined) found.add(index);
      }
    return found;
  };

  const byThickness = new Map<number, { amount: number | null; ids: string[] }>();
  for (const group of data.totals) {
    if (group.kind !== kind) continue;
    const lintel = group.element === 'lintel';
    // Площадь перемычки стеной не считается; объём её в сумме кладки есть.
    if (lintel && kind === 'frame_partition') continue;
    const amount = kind === 'frame_partition' ? group.wall_area_m2 : group.volume_m3;
    const current = byThickness.get(group.thickness_mm) ?? { amount: null, ids: [] };
    byThickness.set(group.thickness_mm, {
      amount: amount === null ? current.amount : (current.amount ?? 0) + amount,
      ids: [...current.ids, ...groupIds(data.constructions, group)],
    });
  }
  const items: IWallItem[] = [...byThickness]
    .sort(([a], [b]) => b - a)
    .map(([thickness, { amount, ids }]) => ({
      key: `${kind}:${thickness}`,
      label: constructionName(kind, thickness),
      short: `${formatNumber(thickness, 0)} мм`,
      amount,
      value: amount === null ? 'нет объёма' : amountText(amount, unit),
      layers: layersOf(ids),
    }));

  for (const [status, text] of [
    ['thickness_check', 'без толщины'],
    ['height_missing', 'без высоты'],
  ] as const) {
    const ids = data.constructions
      .filter((item) => item.kind === kind && item.computed.status === status)
      .map((item) => item.id);
    if (ids.length === 0) continue;
    items.push({
      key: `${kind}:${status}`,
      label: `${constructionName(kind, null)} ${text}`,
      short: text,
      amount: null,
      value: pieces(ids.length),
      layers: layersOf(ids),
    });
  }
  return items;
};

/** Толщины, связанные общими слоями: скрыть их можно только вместе. */
const bySharedLayers = (items: readonly IWallItem[]): IWallItem[][] => {
  let clusters: { items: IWallItem[]; layers: Set<number> }[] = [];
  for (const item of items) {
    const linked = clusters.filter((cluster) =>
      [...item.layers].some((index) => cluster.layers.has(index)),
    );
    const merged = {
      items: [...linked.flatMap((cluster) => cluster.items), item],
      layers: new Set([...linked.flatMap((cluster) => [...cluster.layers]), ...item.layers]),
    };
    const first = linked[0];
    clusters =
      first === undefined
        ? [...clusters, merged]
        : clusters.flatMap((cluster) =>
            cluster === first ? [merged] : linked.includes(cluster) ? [] : [cluster],
          );
  }
  return clusters.map((cluster) => cluster.items);
};

const wallRows = (
  data: CadConstructionsRead,
  kind: 'masonry' | 'frame_partition',
  layers: IBriefLayers | null,
): IBriefRow[] => {
  const layerIndex = new Map((layers?.layers ?? []).map((name, index) => [name, index]));
  const unit = kind === 'frame_partition' ? 'м²' : 'м³';
  return bySharedLayers(wallItems(data, kind, layerIndex)).flatMap((items): IBriefRow[] => {
    const [first] = items;
    if (first === undefined) return [];
    const toggle = layerToggle(layers, [...new Set(items.flatMap((item) => [...item.layers]))]);
    const color = `var(${MASONRY_COLOR_TOKEN})`;
    if (items.length === 1)
      return [
        {
          key: first.key,
          color,
          label: first.label,
          name: lowerFirst(first.label),
          value: first.value,
          lines: [],
          toggle,
        },
      ];
    const known = items.flatMap((item) => (item.amount === null ? [] : [item.amount]));
    const label = constructionName(kind, null);
    return [
      {
        key: first.key,
        color,
        label,
        name: `${lowerFirst(label)} ${items.map((item) => item.short).join(', ')}`,
        value:
          known.length === 0
            ? null
            : amountText(
                known.reduce((sum, amount) => sum + amount, 0),
                unit,
              ),
        lines: items.map((item) => ({ key: item.key, label: item.short, value: item.value })),
        toggle,
      },
    ];
  });
};

const MONOLITH_ROWS: readonly {
  readonly category: CadExtraCategory;
  readonly flag: 'monolithVertical' | 'monolithColumn' | 'slab';
  readonly kinds: readonly ConstructionKind[];
  readonly label: string;
  readonly token: string;
}[] = [
  {
    category: 'monolith_vertical',
    flag: 'monolithVertical',
    kinds: ['monolith_wall', 'monolith_pylon'],
    label: 'Монолит, стены',
    token: MONOLITH_COLOR_TOKEN,
  },
  {
    category: 'monolith_column',
    flag: 'monolithColumn',
    kinds: ['monolith_column'],
    label: 'Монолит, колонны',
    token: MONOLITH_COLOR_TOKEN,
  },
  {
    category: 'slab',
    flag: 'slab',
    kinds: ['floor_slab'],
    label: 'Плита перекрытия',
    token: '--cad-construction-slab',
  },
];

const monolithRows = (
  data: CadConstructionsRead,
  layers: IBriefLayers | null,
  byKr: boolean,
): IBriefRow[] =>
  MONOLITH_ROWS.flatMap(({ category, flag, kinds, label, token }): IBriefRow[] => {
    if (!data.constructions.some((item) => kinds.includes(item.kind))) return [];
    const groups = data.totals.filter((group) => kinds.includes(group.kind));
    const sum = groups.every((group) => group.volume_m3 === null)
      ? null
      : sumWithLintels(groups, () => true);
    const categories = layers?.categories ?? null;
    const monolithLayers =
      category === 'slab'
        ? []
        : (layers?.layers ?? []).flatMap((name, index) => (isMonolithLayer(name) ? [index] : []));
    const layerOff =
      monolithLayers.length > 0 &&
      monolithLayers.every((index) => layers?.visibleLayers.has(index) !== true);
    return [
      {
        key: category,
        color: `var(${token})`,
        label,
        name: lowerFirst(label),
        value: byKr ? BY_KR : sum === null ? 'нет объёма' : amountText(sum.volume_m3, 'м³'),
        lines: [],
        toggle: categories && {
          visibility: categories[flag] && !layerOff ? 'shown' : 'hidden',
          onChange: (visible) => {
            // Скрыт не вид монолита, а его слой - строкой «Контуры»: возвращаем слой.
            if (visible && categories[flag]) layers?.onSetLayersHidden(monolithLayers, false);
            else categories.onChange(category, visible);
          },
        },
      },
    ];
  });

/** Двери и окна листа: счёт тот же, что в «Итоге», скрывает их группа слоёв DXF. */
const openingRows = (data: CadConstructionsRead, layers: IBriefLayers | null): IBriefRow[] => {
  const names = layers?.layers ?? [];
  const groups = groupLayers(names);
  const tokens = layerColorTokens(names);
  return (
    [
      ['door', 'doors', 'Двери'],
      ['window', 'windows', 'Окна'],
    ] as const
  ).flatMap(([kind, group, label]): IBriefRow[] => {
    const count = data.openings.filter((opening) => opening.kind === kind).length;
    if (count === 0) return [];
    const indices = groups.find((item) => item.key === group)?.indices ?? [];
    const token = tokens[indices[0] ?? -1];
    const toggle = layerToggle(layers, indices);
    const planOnly = indices.every((index) => categoryOfLayer(names[index] ?? '') === null);
    return [
      {
        key: kind,
        color: token === undefined ? null : `var(${token})`,
        label,
        name: lowerFirst(label),
        value: pieces(count),
        lines: [],
        toggle: toggle && { ...toggle, disabled: layers?.only3d === true && planOnly },
      },
    ];
  });
};

/** Лист, посчитанный по DXF: монолит, кладка и перегородки по толщинам, проёмы. */
export const constructionRows = (
  data: CadConstructionsRead,
  layers: IBriefLayers | null,
  byKr: boolean,
): readonly IBriefRow[] => [
  ...monolithRows(data, layers, byKr),
  ...wallRows(data, 'masonry', layers),
  ...wallRows(data, 'frame_partition', layers),
  ...openingRows(data, layers),
];

/**
 * Оговорка о допущениях: высота стен или толщина плиты взята не с чертежа. На листе АР монолит
 * итога не даёт, и его допущения здесь ни при чём.
 */
export const assumptionNote = (data: CadConstructionsRead, byKr: boolean): string | null => {
  const { heights, totals } = data;
  const has = (pick: (kind: ConstructionKind) => boolean): boolean =>
    totals.some((group) => pick(group.kind));
  const walls = has((kind) => !isFloorSlab(kind) && !(byKr && isMonolith(kind)));
  const slab = !byKr && has(isFloorSlab);
  const parts = [
    walls && heights.wall_height_source === 'assumption' && heights.wall_height_mm !== null
      ? `высота стен ${metres(heights.wall_height_mm)} м`
      : null,
    slab &&
    heights.slab_thickness.source === 'assumption' &&
    heights.slab_thickness.value_mm !== null
      ? `толщина плиты ${metres(heights.slab_thickness.value_mm)} м`
      : null,
  ].filter((part) => part !== null);
  return parts.length === 0 ? null : `Принято допущением: ${parts.join(', ')}`;
};

/**
 * Все контуры разом, вместе с монолитом и плитой, - на листе остаётся чистый чертёж. Скрыта часть
 * слоёв - нажатие скрывает остальные, а следующее возвращает ту же часть.
 */
export const contoursToggle = (
  layers: IBriefLayers | null,
  data: CadConstructionsRead | null = null,
): IBriefToggle | null => {
  if (layers?.onContoursVisible === undefined) return null;
  const { onContoursVisible, categories = null } = layers;
  const kinds = new Set(data?.constructions.map((item) => item.kind));
  const monolithLayer = layers.layers.some(isMonolithLayer);
  // Монолит и плита - строки без своего слоя: считаем те, что на листе есть.
  const rows = MONOLITH_ROWS.filter((row) =>
    data === null
      ? monolithLayer && row.category !== 'slab'
      : row.kinds.some((kind) => kinds.has(kind)),
  );
  const shown = [
    ...layers.layers.flatMap((name, index) =>
      categories !== null && isMonolithLayer(name) ? [] : [layers.visibleLayers.has(index)],
    ),
    ...(categories === null ? [] : rows.map((row) => categories[row.flag])),
  ];
  if (shown.length === 0) return null;
  const visibility: BriefVisibility = shown.every(Boolean)
    ? 'shown'
    : shown.some(Boolean)
      ? 'mixed'
      : 'hidden';
  return { visibility, onChange: () => onContoursVisible(visibility === 'hidden') };
};

/* ------------------------------------------------------------------------- лист КР */

/** Класс контуров листа КР: строка спецификации и слой, которым он рисуется. */
export interface IMaskClass<K extends string> {
  readonly key: string;
  readonly label: string;
  readonly swatch: string;
  readonly count: number | null;
  readonly areaM2: number | null;
  readonly layer: K;
}

const maskAmount = ({ count, areaM2 }: IMaskClass<string>): string =>
  areaM2 !== null
    ? `${amountText(areaM2, 'м²')}${count === null ? '' : `, ${pieces(count)}`}`
    : pieces(count ?? 0);

/** Лист КР: классы контуров спецификации. Классы одного слоя скрываются одной строкой. */
export const maskRows = <K extends string>(
  classes: readonly IMaskClass<K>[],
  layers: Readonly<Record<K, boolean>>,
  onSetLayer: (layer: K) => void,
  disabled: boolean,
): readonly IBriefRow[] => {
  const byLayer = new Map<K, IMaskClass<K>[]>();
  for (const item of classes) {
    const bucket = byLayer.get(item.layer);
    if (bucket) bucket.push(item);
    else byLayer.set(item.layer, [item]);
  }
  return [...byLayer].flatMap(([layer, items]): IBriefRow[] => {
    const [first] = items;
    if (first === undefined) return [];
    const single = items.length === 1;
    return [
      {
        key: layer,
        color: first.swatch,
        label: items
          .map((item, index) => (index === 0 ? item.label : lowerFirst(item.label)))
          .join(', '),
        name: items.map((item) => lowerFirst(item.label)).join(', '),
        value: single ? maskAmount(first) : null,
        lines: single
          ? []
          : items.map((item) => ({ key: item.key, label: item.label, value: maskAmount(item) })),
        toggle: {
          visibility: layers[layer] ? 'shown' : 'hidden',
          onChange: () => onSetLayer(layer),
          disabled,
        },
      },
    ];
  });
};

/** Почему на листе КР нет м³: на контурах высоты нет, а без масштаба нет и площади. */
export const maskVolumeNote = (
  sheet: Pick<CadMonolithSheetRead, 'scale_confirmed'>,
  hasArea: boolean,
): string => {
  if (!sheet.scale_confirmed) return 'Масштаб листа не подтверждён: м² и м³ не посчитаны';
  return hasArea
    ? 'Высота на листе не задана: м³ не посчитаны'
    : 'Известно только число контуров: м² и м³ не посчитаны';
};

/** Подпись количеств: непринятое не выдаём за итог. Лист принят или состояние ещё неизвестно - подписи нет. */
export const amountsCaption = (status: ISheetStatus | null, oldRun = false): string | null => {
  if (oldRun) return 'прежний расчёт';
  if (status === null || status.label === SHEET_STATUS.reviewed.label) return null;
  if (status.label === SHEET_STATUS.review.label) return 'на проверке';
  if (status.label === SHEET_STATUS.running.label) return 'прежний расчёт';
  return 'лист не принят';
};
