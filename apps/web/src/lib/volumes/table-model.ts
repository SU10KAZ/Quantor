import type {
  ProjectVolumeGroupRead,
  ProjectVolumeObjectRead,
  ProjectVolumeSourceRead,
  ProjectVolumesRead,
  VorFillItemRead,
  VorFillRead,
  VorQuantityRead,
} from '@quantor/api-client';

/**
 * Таблица «Объёмы»: чистые функции без сети и React. Здесь ничего не складывается и не вычитается:
 * суммы, разбивка по приёмке и разница с ВОР приходят готовыми, модель только выбирает, что показать.
 * Сложение по этажам - в `floors-model.ts`.
 */

export type VolumeUnit = VorQuantityRead['unit'];
export type VolumeKind = ProjectVolumeGroupRead['kind'];

/** Величина ячейки. «Нет в этой части» и «не посчитано» - разные вещи, и ни одна из них не 0. */
export type Amount =
  | { readonly state: 'value'; readonly value: number; readonly incomplete: boolean }
  | { readonly state: 'none' }
  | { readonly state: 'unknown' };

const NONE: Amount = { state: 'none' };
const UNKNOWN: Amount = { state: 'unknown' };

export const amountOf = (
  quantities: readonly VorQuantityRead[] | null | undefined,
  unit: VolumeUnit,
  incomplete: boolean,
): Amount => {
  if (quantities === null || quantities === undefined) return UNKNOWN;
  const found = quantities.find((quantity) => quantity.unit === unit);
  if (found) return { state: 'value', value: found.value, incomplete };
  return incomplete ? UNKNOWN : NONE;
};

/** Величина строки по приёмке листов; `null` - итог посчитан до разделения, нужен пересчёт. */
export interface IParts {
  readonly accepted: Amount;
  readonly review: Amount;
}

const partsOf = (split: ProjectVolumeObjectRead['split'], unit: VolumeUnit): IParts | null =>
  split
    ? {
        accepted: amountOf(split.accepted, unit, split.accepted_incomplete),
        review: amountOf(split.review, unit, split.review_incomplete),
      }
    : null;

// Главная величина вида: ею строка подписана, остальные стоят в раскрытии.
const UNIT_ORDER: Readonly<Record<VolumeKind, readonly VolumeUnit[]>> = {
  concrete: ['m3', 'm2', 'm', 'pcs'],
  masonry: ['m3', 'm2', 'm', 'pcs'],
  partition: ['m2', 'm3', 'm', 'pcs'],
  door: ['pcs', 'm2', 'm', 'm3'],
  finish: ['m2', 'm', 'm3', 'pcs'],
  roof: ['m2', 'm3', 'm', 'pcs'],
  waterproofing: ['m2', 'm', 'm3', 'pcs'],
  underground: ['m2', 'm', 'm3', 'pcs'],
};

const mainUnit = (kind: VolumeKind, quantities: readonly VorQuantityRead[]): VolumeUnit => {
  const order = UNIT_ORDER[kind];
  return (
    order.find((unit) => quantities.some((quantity) => quantity.unit === unit)) ?? order[0] ?? 'm3'
  );
};

/* ------------------------------------------------------------------------- связь с ВОР */

/**
 * Что стоит в ВОР против конструкции. Количество ВОР показывается, только когда позиция и
 * конструкция связаны один к одному: иначе одно число ВОР повторилось бы в нескольких строках или
 * его пришлось бы складывать.
 */
export type VorMatch =
  | { readonly state: 'unlinked' }
  | { readonly state: 'single'; readonly item: VorFillItemRead }
  | {
      readonly state: 'shared';
      readonly items: readonly VorFillItemRead[];
      /** Названия конструкций, с которыми позиция общая. */
      readonly others: readonly string[];
    }
  | { readonly state: 'several'; readonly items: readonly VorFillItemRead[] };

export type VorIndex = ReadonlyMap<string, readonly VorFillItemRead[]>;

export const indexVor = (fill: Pick<VorFillRead, 'items'>): VorIndex => {
  const index = new Map<string, VorFillItemRead[]>();
  for (const item of fill.items) {
    for (const key of item.group_keys) {
      const known = index.get(key);
      if (known) known.push(item);
      else index.set(key, [item]);
    }
  }
  return index;
};

export const vorMatch = (
  index: VorIndex,
  groupKey: string,
  titles: ReadonlyMap<string, string> = new Map(),
): VorMatch => {
  const items = index.get(groupKey) ?? [];
  const [item] = items;
  if (item === undefined) return { state: 'unlinked' };
  if (items.length > 1) return { state: 'several', items };
  if (item.group_keys.length < 2) return { state: 'single', item };
  const others = item.group_keys
    .filter((key) => key !== groupKey)
    .flatMap((key) => titles.get(key) ?? []);
  return { state: 'shared', items, others };
};

/** Разница с ВОР: число сервера либо слова, почему числа нет. */
export type Difference =
  | { readonly state: 'value'; readonly value: number }
  | { readonly state: 'words'; readonly text: string; readonly reason: string };

const words = (text: string, reason: string): Difference => ({ state: 'words', text, reason });

const AWAITING = words('ждёт приёмки', 'Часть листов ещё не принята');

/** Порядок причин: единица, приёмка, полнота, нет количества. */
export const itemDifference = (item: VorFillItemRead): Difference => {
  if (item.status === 'no_quantor') {
    return words('нет данных', 'Связанной конструкции в расчёте нет');
  }
  if (item.status === 'unit_mismatch') {
    return words('другая единица', 'У конструкции нет величины в единице позиции ВОР');
  }
  if (item.awaiting) return AWAITING;
  if (item.incomplete) {
    return words('неполно', 'Часть величин Quantor не посчитана');
  }
  if (item.customer_quantity === null) {
    return words('нет в ВОР', 'У позиции ВОР не указано количество');
  }
  return item.difference === null
    ? words('нет данных', 'Quantor количество не посчитал')
    : { state: 'value', value: item.difference };
};

// Сохранённый итог и сравнение округлены до 4 знаков каждый: сумма вкладов расходится сильнее.
const SAME = 0.01;

/**
 * Разница в строке таблицы. Строка взята из сохранённого итога, а сравнение сервер считает заново:
 * если они разошлись, разница относилась бы не к показанному числу.
 */
export const rowDifference = (
  item: VorFillItemRead,
  parts: IParts | null,
  total: Amount,
): Difference => {
  const own = itemDifference(item);
  if (own.state === 'words') return own;
  if (parts !== null && parts.review.state !== 'none') return AWAITING;
  const same =
    total.state === 'value' &&
    item.quantor_quantity !== null &&
    Math.abs(total.value - item.quantor_quantity) <= SAME;
  return same ? own : words('пересчитать', 'После расчёта листы менялись');
};

/* ------------------------------------------------------------------------------- этажи */

/** Корпус листа: ключ - версия документа и страница. */
export type BuildingIndex = ReadonlyMap<string, string>;

export interface FloorPlace {
  /** `null` - корпус в проекте один или у листа не определён. */
  readonly building: string | null;
  readonly floor: number | null;
  readonly label: string;
  /** `false` - у листа этаж не определён, строка несёт вклад всего листа. */
  readonly known: boolean;
}

/** Вклад одного листа в один этаж. */
export interface IFloorEntry extends FloorPlace {
  readonly key: string;
  readonly source: ProjectVolumeSourceRead;
  /** `null` - итог посчитан до разделения по приёмке. */
  readonly accepted: boolean | null;
  readonly amount: Amount;
  readonly quantities: readonly VorQuantityRead[];
}

export const UNKNOWN_FLOOR = 'Без этажа';

export const placeText = ({ building, label }: FloorPlace): string =>
  building === null ? label : `${building}, ${label}`;

const sourceKey = (source: ProjectVolumeSourceRead): string =>
  `${source.revision_id}:${source.page_index}:${source.view}`;

// Пустой вклад листа - величина не определена, а не ноль.
const entryAmount = (
  quantities: readonly VorQuantityRead[] | null | undefined,
  unit: VolumeUnit,
  incomplete: boolean,
): Amount => (quantities?.length ? amountOf(quantities, unit, incomplete) : UNKNOWN);

const entriesOf = (
  source: ProjectVolumeSourceRead,
  unit: VolumeUnit,
  buildings: BuildingIndex,
  divided: boolean,
): readonly IFloorEntry[] => {
  const accepted = divided ? source.state === 'done' : null;
  const building = buildings.get(`${source.revision_id}:${source.page_index}`) ?? null;
  const incomplete = source.incomplete === true;
  const floors = source.floors ?? [];
  if (floors.length === 0) {
    return [
      {
        key: `${sourceKey(source)}:-`,
        building,
        floor: null,
        label: UNKNOWN_FLOOR,
        known: false,
        source,
        accepted,
        amount: entryAmount(source.quantities, unit, incomplete),
        quantities: source.quantities ?? [],
      },
    ];
  }
  return floors.map((floor) => ({
    key: `${sourceKey(source)}:${floor.floor ?? ''}:${floor.label}`,
    building,
    floor: floor.floor,
    label: floor.label,
    known: true,
    source,
    accepted,
    amount: entryAmount(floor.quantities, unit, incomplete),
    quantities: floor.quantities,
  }));
};

const compareBuildings = (a: string | null, b: string | null): number => {
  if (a === b) return 0;
  if (a === null) return 1;
  return b === null ? -1 : a.localeCompare(b, 'ru', { numeric: true });
};

/**
 * Корпус за корпусом, этажи сверху вниз, как в разрезе; уровни без номера - после этажей, листы без
 * этажа - последними.
 */
export const compareFloors = (a: FloorPlace, b: FloorPlace): number => {
  if (a.known !== b.known) return a.known ? -1 : 1;
  const building = compareBuildings(a.building, b.building);
  if (building !== 0) return building;
  if (a.floor !== b.floor) {
    if (a.floor === null) return 1;
    if (b.floor === null) return -1;
    return b.floor - a.floor;
  }
  return a.label.localeCompare(b.label, 'ru');
};

/* ------------------------------------------------------------------------------ строки */

export interface IVolumeRow {
  readonly key: string;
  readonly title: string;
  readonly unit: VolumeUnit;
  readonly parts: IParts | null;
  readonly total: Amount;
  /** Остальные величины конструкции: у кладки кроме м³ есть м² и м. */
  readonly others: readonly VorQuantityRead[];
  readonly note: string | null;
  readonly incomplete: boolean;
  readonly entries: readonly IFloorEntry[];
  /** `null` - ВОР не загружен или сравнение ещё читается. */
  readonly vor: VorMatch | null;
}

export interface IVolumeSection {
  readonly kind: VolumeKind;
  readonly title: string;
  readonly unit: VolumeUnit;
  /** `null` вместе с `undivided = false` - итога вида нет: слои отделки и кровли не складываются. */
  readonly parts: IParts | null;
  readonly undivided: Amount | null;
  readonly incompleteReason: string | null;
  readonly unavailable: string | null;
  readonly gaps: NonNullable<ProjectVolumeGroupRead['gaps']>;
  readonly rows: readonly IVolumeRow[];
}

/** Единица позиции ВОР, если величина в ней у конструкции есть: иначе сравнивать было бы нечего. */
const rowUnit = (
  kind: VolumeKind,
  object: ProjectVolumeObjectRead,
  match: VorMatch | null,
): VolumeUnit => {
  const wanted = match?.state === 'single' ? match.item.unit : null;
  return wanted !== null && object.quantities.some((quantity) => quantity.unit === wanted)
    ? wanted
    : mainUnit(kind, object.quantities);
};

const rowOf = (
  kind: VolumeKind,
  object: ProjectVolumeObjectRead,
  index: VorIndex | null,
  buildings: BuildingIndex,
  titles: ReadonlyMap<string, string>,
): IVolumeRow => {
  const vor = index === null ? null : vorMatch(index, object.group_key, titles);
  const unit = rowUnit(kind, object, vor);
  return {
    key: object.group_key,
    title: object.title,
    unit,
    parts: partsOf(object.split, unit),
    total: amountOf(object.quantities, unit, object.incomplete),
    others: object.quantities.filter((quantity) => quantity.unit !== unit),
    note: object.note ?? null,
    incomplete: object.incomplete,
    entries: object.sources
      .flatMap((source) => entriesOf(source, unit, buildings, Boolean(object.split)))
      .sort((a, b) => compareFloors(a, b) || a.source.label.localeCompare(b.source.label, 'ru')),
    vor,
  };
};

export const volumeSections = (
  volumes: Pick<ProjectVolumesRead, 'groups'>,
  index: VorIndex | null,
  buildings: BuildingIndex = new Map(),
): readonly IVolumeSection[] => {
  const titles = new Map(
    volumes.groups.flatMap(({ objects }) =>
      objects.map((object) => [object.group_key, object.title]),
    ),
  );
  return volumes.groups.map((group) => {
    const unit = mainUnit(group.kind, group.quantities);
    const summed = group.quantities.length > 0;
    return {
      kind: group.kind,
      title: group.title,
      unit,
      parts: summed ? partsOf(group.split, unit) : null,
      undivided: summed && !group.split ? amountOf(group.quantities, unit, group.incomplete) : null,
      incompleteReason: group.incomplete ? group.incomplete_reason : null,
      unavailable: group.unavailable,
      gaps: group.gaps ?? [],
      rows: group.objects.map((object) => rowOf(group.kind, object, index, buildings, titles)),
    };
  });
};

/* ------------------------------------------------------------------- состояние страницы */

/** Итог посчитан до разделения по приёмке: что принято, из него не узнать. */
export const isUndivided = (volumes: Pick<ProjectVolumesRead, 'computed_at' | 'groups'>): boolean =>
  volumes.computed_at !== null &&
  volumes.groups.some((group) => group.objects.some((object) => !object.split));

export type PrimaryAction = 'compute' | 'upload' | 'export';

/** Главная кнопка страницы - одна. `hasVor = null` - ещё не известно, есть ли ВОР. */
export const primaryAction = (state: {
  readonly computed: boolean;
  readonly hasVor: boolean | null;
  readonly canUpload: boolean;
}): PrimaryAction | null => {
  if (!state.computed) return 'compute';
  if (state.hasVor === null || !state.canUpload) return null;
  return state.hasVor ? 'export' : 'upload';
};
