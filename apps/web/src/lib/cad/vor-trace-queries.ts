'use client';

/**
 * Готовность ВОР к выгрузке и трассировка до элемента (ADR-0081): запросы, подписи и фильтры таблицы.
 * Ключи лежат под ключом сравнения: пересчёт и смена связей перечитывают их вместе с ним.
 */

import {
  readVorItemTrace,
  readVorObjectTrace,
  readVorReadiness,
  type ReadVorItemTraceData,
  type VorFillItemRead,
  type VorFillRead,
  type VorObjectRead,
  type VorReadinessRead,
  type VorTraceEntryRead,
  type VorTracePageRead,
} from '@quantor/api-client';
import { keepPreviousData, useQuery, type UseQueryResult } from '@tanstack/react-query';

import type { BadgeTone } from '@/components/ui';
import { extractCode } from '@/lib/errors';
import { unwrap } from '@/lib/queries';
import { vorFillKey } from '@/lib/vor-fill/queries';

export type VorStatus = NonNullable<VorTraceEntryRead['verification_status']>;
export type VorKrAr = NonNullable<VorTraceEntryRead['kr_ar_status']>;
export type VorFlag = NonNullable<VorObjectRead['completeness_flags']>[number];
export type VorTraceParams = NonNullable<ReadVorItemTraceData['query']>;

/* --------------------------------------------------------------------- запросы */

/** Строк трассировки на странице окна. */
export const VOR_TRACE_LIMIT = 50;

const retryNetworkOnly = (count: number, error: unknown): boolean =>
  extractCode(error) === 'NETWORK_ERROR' && count < 2;

export const vorReadinessKey = (projectId: string) =>
  [...vorFillKey(projectId), 'readiness'] as const;

const vorTraceKey = (
  projectId: string,
  scope: 'item' | 'object',
  id: string,
  params: VorTraceParams,
) =>
  [
    ...vorFillKey(projectId),
    'trace',
    scope,
    id,
    params.limit ?? null,
    params.offset ?? null,
    params.status ?? null,
    params.floor ?? null,
  ] as const;

/** Счётчики готовности. Это дополнение к таблице: без них она работает, поэтому повторов нет. */
export const useVorReadiness = (
  projectId: string,
  enabled: boolean,
): UseQueryResult<VorReadinessRead, unknown> =>
  useQuery({
    queryKey: vorReadinessKey(projectId),
    enabled,
    staleTime: 60_000,
    queryFn: async () =>
      unwrap(await readVorReadiness({ throwOnError: true, path: { project_id: projectId } })),
    retry: false,
  });

/** Вклады элементов в позицию ВОР. Прежняя страница держится, пока читается следующая. */
export const useVorItemTrace = (
  projectId: string,
  vorItemId: string | null,
  params: VorTraceParams,
  enabled: boolean,
): UseQueryResult<VorTracePageRead, unknown> =>
  useQuery({
    queryKey: vorTraceKey(projectId, 'item', vorItemId ?? '', params),
    enabled: enabled && vorItemId !== null,
    staleTime: 60_000,
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(
        await readVorItemTrace({
          throwOnError: true,
          path: { project_id: projectId, vor_item_id: vorItemId ?? '' },
          query: params,
        }),
      ),
    retry: retryNetworkOnly,
  });

/** Вклады элементов в объект Quantor, в том числе не связанный с ВОР. */
export const useVorObjectTrace = (
  projectId: string,
  groupKey: string | null,
  params: VorTraceParams,
  enabled: boolean,
): UseQueryResult<VorTracePageRead, unknown> =>
  useQuery({
    queryKey: vorTraceKey(projectId, 'object', groupKey ?? '', params),
    enabled: enabled && groupKey !== null,
    staleTime: 60_000,
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(
        await readVorObjectTrace({
          throwOnError: true,
          path: { project_id: projectId, group_key: groupKey ?? '' },
          query: params,
        }),
      ),
    retry: retryNetworkOnly,
  });

/* --------------------------------------------------------------------- подписи */

export const VOR_STATUS_BADGES: Readonly<
  Record<VorStatus, { readonly label: string; readonly tone: BadgeTone }>
> = {
  verified: { label: 'Подтверждено', tone: 'success' },
  assumed: { label: 'Допущение', tone: 'accent' },
  review_pending: { label: 'На проверке', tone: 'neutral' },
  incomplete: { label: 'Неполно', tone: 'warning' },
  clash_open: { label: 'Коллизия', tone: 'danger' },
  hold_do_not_guess: { label: 'HOLD', tone: 'danger' },
};

export const VOR_KR_AR_LABELS: Readonly<Record<VorKrAr, string>> = {
  kr_confirmed: 'подтверждено КР',
  ar_only: 'только АР',
  ar_suppressed_by_kr: 'АР не суммируется: учтено по КР',
  conflict_hold: 'КР и АР противоречат друг другу',
  not_applicable: 'не применимо',
};

export const isVorKrAr = (value: string | null | undefined): value is VorKrAr =>
  typeof value === 'string' && Object.hasOwn(VOR_KR_AR_LABELS, value);

/** Подписи совпадают с листом трассировки в Excel. */
export const VOR_FLAG_LABELS: Readonly<Record<VorFlag, string>> = {
  missing_height: 'нет высоты',
  missing_thickness: 'нет толщины',
  missing_material: 'нет материала',
  lintel_no_volume: 'перемычка без объёма',
  window_infill_unassigned: 'заполнение под окнами без материала',
  unaccepted_sheet: 'лист не принят',
  unapproved_view: 'вид не утверждён',
  open_remark: 'открытое замечание',
  open_clash_critical: 'открытая критическая коллизия',
  open_clash_major: 'открытая значительная коллизия',
  kr_ar_conflict: 'противоречие КР и АР',
  hold_do_not_guess: 'источник не доказан',
  skill_assumption: 'допущение',
  unknown_floor_assignment: 'этаж не определён',
  overview_overlap_risk: 'возможен повтор с общего плана',
  unverified_slab_hole: 'отверстие в плите не проверено',
  missing_ifc_export: 'нет в выгрузке IFC',
  double_allocation_risk: 'риск двойного учёта',
  unit_mismatch: 'единицы не совпадают',
  split_unavailable: 'нет разбивки по приёмке',
  key_fallback_block_name: 'тип определён по имени блока',
};

const RESOLUTION_LABELS: Readonly<Record<string, string>> = {
  confirmed: 'подтверждено человеком',
  auto_parsed: 'прочитано с чертежа',
  rule_derived: 'выведено правилом',
  ai_resolved: 'решение ИИ',
  skill_assumption: 'допущение',
};

/** Незнакомый источник показывается кодом сервера, а не скрывается. */
export const resolutionSourceText = (source: string): string => RESOLUTION_LABELS[source] ?? source;

/* --------------------------------------------------------------------- фильтры */

export type VorContour = 'all' | 'KR' | 'AR';
export type VorDomain =
  | 'monolith'
  | 'masonry'
  | 'door'
  | 'lift'
  | 'stair'
  | 'finish'
  | 'roof'
  | 'waterproofing'
  | 'facade';

export interface IVorFilters {
  readonly contour: VorContour;
  readonly status: VorStatus | 'all';
  readonly domain: VorDomain | 'all';
  readonly verifiedOnly: boolean;
}

export const NO_VOR_FILTERS: IVorFilters = {
  contour: 'all',
  status: 'all',
  domain: 'all',
  verifiedOnly: false,
};

export const hasVorFilters = (filters: IVorFilters): boolean =>
  filters.contour !== 'all' ||
  filters.status !== 'all' ||
  filters.domain !== 'all' ||
  filters.verifiedOnly;

// От худшего к лучшему, как на сервере.
const WORST_FIRST: readonly VorStatus[] = [
  'hold_do_not_guess',
  'clash_open',
  'incomplete',
  'review_pending',
  'assumed',
  'verified',
];

const FLAG_STATUS: Readonly<Partial<Record<VorFlag, VorStatus>>> = {
  hold_do_not_guess: 'hold_do_not_guess',
  kr_ar_conflict: 'hold_do_not_guess',
  open_clash_critical: 'clash_open',
  open_clash_major: 'clash_open',
  missing_height: 'incomplete',
  missing_thickness: 'incomplete',
  missing_material: 'incomplete',
  lintel_no_volume: 'incomplete',
  window_infill_unassigned: 'incomplete',
  unit_mismatch: 'incomplete',
  unaccepted_sheet: 'review_pending',
  unapproved_view: 'review_pending',
  open_remark: 'review_pending',
  split_unavailable: 'review_pending',
  skill_assumption: 'assumed',
};

const worstOf = (found: ReadonlySet<VorStatus>): VorStatus =>
  WORST_FIRST.find((status) => found.has(status)) ?? 'verified';

const ownStatuses = (
  row: Pick<
    VorObjectRead,
    'verification_status' | 'kr_ar_status' | 'completeness_flags' | 'incomplete'
  >,
): Set<VorStatus> => {
  const found = new Set<VorStatus>();
  if (row.verification_status) found.add(row.verification_status);
  if (row.kr_ar_status === 'conflict_hold') found.add('hold_do_not_guess');
  if (row.incomplete) found.add('incomplete');
  for (const flag of row.completeness_flags ?? []) {
    const status = FLAG_STATUS[flag];
    if (status !== undefined) found.add(status);
  }
  return found;
};

/** Статус объекта по данным сравнения: те же правила, что у счётчиков сервера. */
export const vorObjectStatus = (object: VorObjectRead): VorStatus => {
  const found = ownStatuses(object);
  const split = object.split ?? null;
  const awaiting =
    split === null ||
    split.review.length > 0 ||
    (split.review_incomplete && object.sources.some((source) => source.state !== 'done'));
  if (awaiting && !object.verification_status) found.add('review_pending');
  if (split !== null && (split.accepted_incomplete || split.review_incomplete)) {
    found.add('incomplete');
  }
  if (object.door_height_source === 'assumption') found.add('assumed');
  return worstOf(found);
};

type ObjectsByKey = ReadonlyMap<string, VorObjectRead>;

/** Худший статус позиции и её объектов. Без количества Quantor подтверждать нечего. */
export const vorItemStatus = (row: VorFillItemRead, objects: ObjectsByKey): VorStatus => {
  const found = ownStatuses(row);
  if (row.awaiting) found.add('review_pending');
  if (row.status === 'no_quantor' || row.status === 'unit_mismatch') found.add('incomplete');
  for (const key of row.group_keys) {
    const object = objects.get(key);
    if (object !== undefined) found.add(vorObjectStatus(object));
  }
  return worstOf(found);
};

const PREFIX_DOMAINS: Readonly<Record<string, VorDomain>> = {
  kr: 'monolith',
  monolith_wall: 'monolith',
  monolith_pylon: 'monolith',
  monolith_column: 'monolith',
  floor_slab: 'monolith',
  masonry: 'masonry',
  door: 'door',
  lift_shaft: 'lift',
  stair_flight: 'stair',
  stair_landing: 'stair',
  finish: 'finish',
  roof: 'roof',
  wet: 'waterproofing',
  underground: 'waterproofing',
  facade: 'facade',
};

const KIND_DOMAINS: Readonly<Partial<Record<VorObjectRead['kind'], VorDomain>>> = {
  kr_monolith: 'monolith',
  door: 'door',
  lift: 'lift',
  stair: 'stair',
  finish: 'finish',
  roof: 'roof',
  waterproofing: 'waterproofing',
  underground: 'waterproofing',
  facade: 'facade',
};

const prefixOf = (groupKey: string): string => groupKey.split('|')[0] ?? '';

/** Каркасные перегородки ни к одному домену списка не относятся: видны только во «Все». */
const domainOf = (groupKey: string, object: VorObjectRead | undefined): VorDomain | null =>
  (object && KIND_DOMAINS[object.kind]) ?? PREFIX_DOMAINS[prefixOf(groupKey)] ?? null;

const disciplineOf = (
  groupKey: string,
  object: VorObjectRead | undefined,
): NonNullable<VorObjectRead['discipline']> =>
  object?.discipline ??
  (object?.kind === 'kr_monolith' || prefixOf(groupKey) === 'kr' ? 'KR' : 'AR');

/** Группы позиции или один объект. «Общее» относится к обоим контурам. */
const matches = (
  filters: IVorFilters,
  status: VorStatus,
  groupKeys: readonly string[],
  objects: ObjectsByKey,
): boolean => {
  const { contour, domain } = filters;
  if (filters.verifiedOnly && status !== 'verified') return false;
  if (filters.status !== 'all' && status !== filters.status) return false;
  if (domain !== 'all' && !groupKeys.some((key) => domainOf(key, objects.get(key)) === domain)) {
    return false;
  }
  return (
    contour === 'all' ||
    groupKeys.some((key) => {
      const discipline = disciplineOf(key, objects.get(key));
      return discipline === contour || discipline === 'COMMON';
    })
  );
};

export interface IVorShown {
  readonly items: readonly VorFillItemRead[];
  readonly unlinked: readonly VorObjectRead[];
}

/** Строки таблицы и «Нет в ВОР» по фильтрам; без фильтров - ответ сервера как есть. */
export const filterVorFill = (
  fill: Pick<VorFillRead, 'items' | 'unlinked' | 'objects'>,
  filters: IVorFilters,
): IVorShown => {
  if (!hasVorFilters(filters)) return fill;
  const objects: ObjectsByKey = new Map(
    [...fill.objects, ...fill.unlinked].map((object) => [object.group_key, object]),
  );
  return {
    items: fill.items.filter((row) =>
      matches(filters, vorItemStatus(row, objects), row.group_keys, objects),
    ),
    unlinked: fill.unlinked.filter((object) =>
      matches(filters, vorObjectStatus(object), [object.group_key], objects),
    ),
  };
};

/**
 * Коллизии и спор КР/АР сервер добавляет только в готовность и трассировку. Сколько таких объектов
 * в строках сравнения ещё не отмечено.
 */
export const unmarkedVorRisks = (
  readiness: VorReadinessRead,
  objects: readonly VorObjectRead[],
): number => {
  const risky = (status: VorStatus): boolean =>
    status === 'clash_open' || status === 'hold_do_not_guess';
  const counted =
    (readiness.by_status?.clash_open ?? 0) + (readiness.by_status?.hold_do_not_guess ?? 0);
  return Math.max(0, counted - objects.filter((item) => risky(vorObjectStatus(item))).length);
};
