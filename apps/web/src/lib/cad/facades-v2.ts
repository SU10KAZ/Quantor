import type {
  FacadeBindingRead,
  FacadeElementQuantity,
  FacadeElementV2,
  FacadesRead,
  FacadeTakeoffRead,
  FacadeViewRead,
  FacadeViewTakeoff,
} from '@quantor/api-client';

/** Чистые правила оболочки фасада: счётчики, состав вида и итоги ведомости по данным сервера. */

type ElementKind = FacadeElementV2['element_kind'];

export interface IFacadeElementRef {
  readonly viewId: string;
  /** Уникален только в пределах вида. */
  readonly elementId: string;
}

/** Без флага сервер этих полей не присылает: вкладка остаётся прежней. */
export const hasFacadesV2 = (data: FacadesRead): boolean =>
  (data.legend_items?.length ?? 0) > 0 ||
  (data.bindings?.length ?? 0) > 0 ||
  data.views.some((view) => (view.elements_v2?.length ?? 0) > 0);

export const OPENING_KINDS: readonly ElementKind[] = [
  'window',
  'curtain_wall',
  'balcony_door',
  'entrance_door',
  'balcony',
  'loggia',
];

export const FINISH_KINDS: readonly ElementKind[] = [
  'cladding_zone',
  'plinth',
  'blind_area',
  'belt_course',
  'cornice',
  'parapet',
];

const COUNT_GROUPS: readonly (readonly [string, readonly ElementKind[]])[] = [
  ['окна', ['window']],
  ['витражи', ['curtain_wall']],
  ['балконы/лоджии', ['balcony', 'loggia']],
  ['двери', ['balcony_door', 'entrance_door']],
  ['зоны облицовки', ['cladding_zone']],
  ['цоколь', ['plinth', 'blind_area']],
  ['пояски', ['belt_course', 'cornice', 'parapet']],
];

export interface IFacadeCount {
  readonly label: string;
  readonly count: number;
}

/** Сколько элементов каждого класса; отклонённые не считаются, нулевые классы не показываются. */
export const facadeElementCounts = (elements: readonly FacadeElementV2[]): IFacadeCount[] =>
  COUNT_GROUPS.map(([label, kinds]) => ({
    label,
    count: elements.filter(
      (item) => item.status !== 'rejected' && kinds.includes(item.element_kind),
    ).length,
  })).filter(({ count }) => count > 0);

export const elementsOfKinds = (
  view: Pick<FacadeViewRead, 'elements_v2'>,
  kinds: readonly ElementKind[],
): FacadeElementV2[] =>
  (view.elements_v2 ?? []).filter((item) => kinds.includes(item.element_kind));

/** Наибольшее отклонение осей вида от плана, мм; `null` - сервер его не прислал. */
export const bindingDeviationMm = (binding: FacadeBindingRead): number | null => {
  const value = binding.axis_transform?.max_deviation_mm;
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
};

/** Коды замечаний привязки без повторов. */
export const bindingIssueCodes = (binding: FacadeBindingRead): string[] => [
  ...new Set(
    (binding.issues ?? [])
      .map((issue) => issue.code)
      .filter((code): code is string => typeof code === 'string'),
  ),
];

/** В пару входят классы, которые на чертеже путают между собой; остальным меняют только отделку. */
const KIND_PAIRS: readonly (readonly ElementKind[])[] = [
  ['window', 'curtain_wall'],
  ['cladding_zone', 'plinth'],
];

export const reclassifyKinds = (kind: ElementKind): readonly ElementKind[] =>
  KIND_PAIRS.find((pair) => pair.includes(kind)) ?? [kind];

/* ------------------------------------------------------------------- ведомость */

export interface IFacadeAreaRow {
  readonly key: string;
  readonly kind: ElementKind;
  readonly system: string;
  readonly grossM2: number;
  readonly deductedM2: number;
  readonly netM2: number;
}

export interface IFacadeAreaTotals {
  readonly rows: readonly IFacadeAreaRow[];
  readonly grossM2: number;
  readonly deductedM2: number;
  readonly netM2: number;
  /** `null` - хотя бы у одного вида контур не определён: остаток неизвестен, а не ноль. */
  readonly unclassifiedM2: number | null;
}

/** Площадь стены дают только зоны отделки: окна и пояски лежат внутри них и удвоили бы итог. */
const isAreaZone = (item: FacadeElementQuantity): boolean =>
  item.element_kind === 'cladding_zone' || item.element_kind === 'plinth';

export const facadeAreaTotals = (views: readonly FacadeViewTakeoff[]): IFacadeAreaTotals => {
  const rows = new Map<string, IFacadeAreaRow>();
  for (const item of views.flatMap((view) => view.elements).filter(isAreaZone)) {
    const key = `${item.element_kind}:${item.system}`;
    const row = rows.get(key);
    rows.set(key, {
      key,
      kind: item.element_kind,
      system: item.system,
      grossM2: (row?.grossM2 ?? 0) + item.s_gross_m2,
      deductedM2: (row?.deductedM2 ?? 0) + item.s_deducted_m2,
      netM2: (row?.netM2 ?? 0) + item.s_net_m2,
    });
  }
  const list = [...rows.values()];
  const sum = (value: (row: IFacadeAreaRow) => number): number =>
    list.reduce((total, row) => total + value(row), 0);
  return {
    rows: list,
    grossM2: sum((row) => row.grossM2),
    deductedM2: sum((row) => row.deductedM2),
    netM2: sum((row) => row.netM2),
    unclassifiedM2: views.reduce<number | null>(
      (total, view) =>
        total === null || view.s_unclassified_m2 === null ? null : total + view.s_unclassified_m2,
      0,
    ),
  };
};

const CONFLICT_CODES: readonly string[] = [
  'facade_binding_conflict',
  'facade_duplicate_view_conflict',
];

/** Вид с конфликтом в площади не входит: о нём говорит только код предупреждения. */
export const hasTakeoffConflict = (takeoff: FacadeTakeoffRead): boolean =>
  takeoff.warnings.some((code) => CONFLICT_CODES.includes(code)) ||
  takeoff.views.some((view) => view.binding_status === 'conflict');
