'use client';

/**
 * Оболочка фасада (ADR-0082, флаг `cad.facades_v2` поверх `cad.export`): легенда отделки, классификация
 * элементов, привязка видов к зданию и ведомость площадей. Ключи ревизии лежат под ключом фасадов:
 * решение по виду и новый разбор перечитывают их вместе с ним. Без флага сервер отвечает отказом,
 * поэтому у каждого запроса есть `enabled`, а отказ не мешает остальной вкладке.
 */

import {
  listCadFacadeBindings,
  listCadFacadeLegend,
  patchCadFacadeLegend,
  putCadFacadeBinding,
  readCadFacadeTakeoff,
  reclassifyCadFacadeElement,
  type FacadeBindingManualRequest,
  type FacadeBindingRead,
  type FacadeElementReclassifyRequest,
  type FacadeElementV2,
  type FacadeLegendItemRead,
  type FacadeLegendPatch,
  type FacadeTakeoffRead,
} from '@quantor/api-client';
import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from '@tanstack/react-query';

import type { BadgeTone } from '@/components/ui';
import { extractCode } from '@/lib/errors';
import { unwrap, useFeatures } from '@/lib/queries';
import { vorFillKey } from '@/lib/vor-fill/queries';

import { CAD_FEATURE } from './access';
import { facadeKeys } from './facades-queries';

export type FacadeBindingStatus = FacadeBindingRead['binding_status'];
export type FacadeElementKind = FacadeElementV2['element_kind'];
export type FacadeSystem = NonNullable<FacadeElementV2['system']>;
export type FacadeItemStatus = FacadeLegendItemRead['status'];

export const FACADES_V2_FEATURE = 'cad.facades_v2';
/** Право записи то же, каким сервер закрывает правки легенды, элементов и привязок. */
export const FACADES_WRITE_PERMISSION = 'document.upload';

export const useFacadesV2Enabled = (): boolean => {
  const features = useFeatures();
  return features[CAD_FEATURE] === true && features[FACADES_V2_FEATURE] === true;
};

/* --------------------------------------------------------------------- запросы */

const ALL_REVISIONS = 'all';
const STALE_MS = 60_000;

const retryNetworkOnly = (count: number, error: unknown): boolean =>
  extractCode(error) === 'NETWORK_ERROR' && count < 2;

/** `revisionId = null` - по всему проекту. */
const scopeKey = (projectId: string, revisionId: string | null) =>
  facadeKeys.revision(projectId, revisionId ?? ALL_REVISIONS);

export const facadeV2Keys = {
  legend: (projectId: string, revisionId: string | null) =>
    [...scopeKey(projectId, revisionId), 'legend'] as const,
  bindings: (projectId: string, revisionId: string | null) =>
    [...scopeKey(projectId, revisionId), 'bindings'] as const,
  takeoff: (projectId: string, revisionId: string | null, revealDepthMm: number | null) =>
    [...scopeKey(projectId, revisionId), 'takeoff', revealDepthMm] as const,
};

/** Образцы отделки из условных обозначений листов. */
export const useFacadeLegend = (
  projectId: string,
  revisionId: string | null,
  enabled: boolean,
): UseQueryResult<FacadeLegendItemRead[], unknown> =>
  useQuery({
    queryKey: facadeV2Keys.legend(projectId, revisionId),
    enabled,
    staleTime: STALE_MS,
    queryFn: async () =>
      unwrap(
        await listCadFacadeLegend({
          throwOnError: true,
          path: { project_id: projectId },
          query: { revision_id: revisionId },
        }),
      ),
    retry: retryNetworkOnly,
  });

/** Привязки видов к зданию: сервер собирает ради них здание, поэтому ответ держится минуту. */
export const useFacadeBindings = (
  projectId: string,
  revisionId: string | null,
  enabled: boolean,
): UseQueryResult<FacadeBindingRead[], unknown> =>
  useQuery({
    queryKey: facadeV2Keys.bindings(projectId, revisionId),
    enabled,
    staleTime: STALE_MS,
    queryFn: async () =>
      unwrap(
        await listCadFacadeBindings({
          throwOnError: true,
          path: { project_id: projectId },
          query: { revision_id: revisionId },
        }),
      ),
    retry: retryNetworkOnly,
  });

export interface IFacadeTakeoffOptions {
  readonly enabled: boolean;
  /** Глубина откоса там, где её нет ни у элемента, ни в легенде. */
  readonly revealDepthMm?: number | null;
}

/** Ведомость площадей принятых видов. Все величины считает сервер. */
export const useFacadeTakeoff = (
  projectId: string,
  revisionId: string | null,
  { enabled, revealDepthMm = null }: IFacadeTakeoffOptions,
): UseQueryResult<FacadeTakeoffRead, unknown> =>
  useQuery({
    queryKey: facadeV2Keys.takeoff(projectId, revisionId, revealDepthMm),
    enabled,
    staleTime: STALE_MS,
    queryFn: async () =>
      unwrap(
        await readCadFacadeTakeoff({
          throwOnError: true,
          path: { project_id: projectId },
          query: { revision_id: revisionId, reveal_depth_mm: revealDepthMm },
        }),
      ),
    retry: retryNetworkOnly,
  });

/* ---------------------------------------------------------------------- записи */

/** Правка меняет и площади, и строки сверки с ВОР. */
const useInvalidateFacades = (projectId: string, revisionId: string | null): (() => void) => {
  const client = useQueryClient();
  return () => {
    void client.invalidateQueries({ queryKey: scopeKey(projectId, revisionId) });
    if (revisionId !== null) {
      void client.invalidateQueries({ queryKey: scopeKey(projectId, null) });
    }
    void client.invalidateQueries({ queryKey: vorFillKey(projectId) });
  };
};

export interface IPatchFacadeLegend {
  readonly itemId: string;
  readonly patch: FacadeLegendPatch;
}

export const usePatchFacadeLegend = (
  projectId: string,
  revisionId: string | null,
): UseMutationResult<FacadeLegendItemRead, unknown, IPatchFacadeLegend> => {
  const invalidate = useInvalidateFacades(projectId, revisionId);
  return useMutation({
    mutationFn: async ({ itemId, patch }) =>
      unwrap(
        await patchCadFacadeLegend({
          throwOnError: true,
          path: { project_id: projectId, legend_item_id: itemId },
          body: patch,
        }),
      ),
    onSuccess: invalidate,
  });
};

export interface IReclassifyFacadeElement {
  readonly viewId: string;
  readonly elementId: string;
  readonly patch: FacadeElementReclassifyRequest;
}

export const useReclassifyFacadeElement = (
  projectId: string,
  revisionId: string | null,
): UseMutationResult<FacadeElementV2, unknown, IReclassifyFacadeElement> => {
  const invalidate = useInvalidateFacades(projectId, revisionId);
  return useMutation({
    mutationFn: async ({ viewId, elementId, patch }) =>
      unwrap(
        await reclassifyCadFacadeElement({
          throwOnError: true,
          path: { project_id: projectId, view_id: viewId, element_id: elementId },
          body: patch,
        }),
      ),
    onSuccess: invalidate,
  });
};

export interface ISaveFacadeBinding {
  readonly viewId: string;
  readonly body: FacadeBindingManualRequest;
}

export const useSaveManualFacadeBinding = (
  projectId: string,
  revisionId: string | null,
): UseMutationResult<FacadeBindingRead, unknown, ISaveFacadeBinding> => {
  const invalidate = useInvalidateFacades(projectId, revisionId);
  return useMutation({
    mutationFn: async ({ viewId, body }) =>
      unwrap(
        await putCadFacadeBinding({
          throwOnError: true,
          path: { project_id: projectId, view_id: viewId },
          body,
        }),
      ),
    onSuccess: invalidate,
  });
};

/* --------------------------------------------------------------------- подписи */

export const FACADE_BINDING_BADGES: Readonly<
  Record<FacadeBindingStatus, { readonly label: string; readonly tone: BadgeTone }>
> = {
  linked: { label: 'Привязан', tone: 'success' },
  weak: { label: 'Слабо', tone: 'warning' },
  ambiguous: { label: 'Неоднозначно', tone: 'warning' },
  unlinked: { label: 'Не привязан', tone: 'neutral' },
  conflict: { label: 'Конфликт', tone: 'danger' },
  manual: { label: 'Вручную', tone: 'accent' },
};

export const FACADE_KIND_LABELS: Readonly<Record<FacadeElementKind, string>> = {
  window: 'Окно',
  curtain_wall: 'Витраж',
  balcony: 'Балкон',
  loggia: 'Лоджия',
  balcony_door: 'Балконная дверь',
  entrance_door: 'Входная дверь',
  plinth: 'Цоколь',
  blind_area: 'Отмостка',
  belt_course: 'Поясок',
  cornice: 'Карниз',
  parapet: 'Парапет',
  cladding_zone: 'Зона облицовки',
};

export const FACADE_SYSTEM_LABELS: Readonly<Record<FacadeSystem, string>> = {
  nvf: 'НВФ',
  sftk: 'СФТК',
  brick: 'Кирпич',
  panel: 'Панели',
  stucco: 'Штукатурка',
  metal_cassette: 'Металлокассеты',
  stone: 'Камень',
  unknown: 'Не определено',
};

export const FACADE_ITEM_STATUS_LABELS: Readonly<Record<FacadeItemStatus, string>> = {
  candidate: 'Кандидат',
  accepted: 'Принят',
  rejected: 'Отклонён',
};

const isFacadeSystem = (value: string): value is FacadeSystem =>
  Object.hasOwn(FACADE_SYSTEM_LABELS, value);

/** В ведомости система приходит строкой: незнакомая показывается кодом сервера. */
export const facadeSystemText = (system: string | null | undefined): string => {
  if (!system) return FACADE_SYSTEM_LABELS.unknown;
  return isFacadeSystem(system) ? FACADE_SYSTEM_LABELS[system] : system;
};

const ISSUE_LABELS: Readonly<Record<string, string>> = {
  facade_area_unclassified: 'Часть площади фасада не отнесена ни к одной отделке',
  facade_reveal_depth_missing: 'Не задана глубина откоса: площадь откосов не посчитана',
  facade_system_unknown: 'У части элементов не определена система отделки',
  facade_element_outside_binding: 'Часть элементов выходит за привязанные грани здания',
  facade_binding_weak: 'Привязка вида слабая',
  facade_binding_ambiguous: 'Вид не посчитан: привязка неоднозначна',
  facade_binding_unlinked: 'Вид не посчитан: не привязан к зданию',
  facade_binding_conflict: 'Вид не посчитан: конфликт привязок',
  facade_binding_linked: 'Вид не посчитан: у привязки нет здания',
  facade_binding_manual: 'Вид не посчитан: в ручной привязке нет здания',
  facade_no_segment: 'У привязки нет участков граней',
  facade_invalid_segment: 'Участок привязки задан неверно',
  facade_invalid_depth: 'Плоскость по глубине задана неверно',
  facade_ambiguous_depth: 'Плоскость по глубине неоднозначна',
  facade_invalid_grid: 'Сетка витража задана неверно',
  facade_invalid_parameters: 'Параметры элемента заданы неверно',
  facade_missing_profile: 'У элемента нет размеров или отметок',
  facade_missing_silhouette: 'Контур фасада не определён',
  facade_storey_elevation_mismatch: 'Отметки этажей не сходятся с планами',
  facade_section_window_mismatch: 'Высоты окон не сходятся с разрезом',
  facade_duplicate_view: 'Грань уже показана на другом виде',
  facade_duplicate_view_conflict: 'Виды одной грани противоречат друг другу',
  facade_scale_unavailable: 'Вид не привязан по отметкам',
  facade_scale_weak: 'Масштаб вида определён по двум отметкам',
  facade_chain_ambiguous: 'Оси вида подходят нескольким граням',
  facade_raster_no_storey_pair: 'На растровом виде нет пары этажей',
  facade_plan_unaligned: 'План этажа не совмещён по осям',
  facade_view_not_linked: 'Общих осей с планами не хватает',
  facade_view_axes_mismatch: 'Шаг осей не сходится с планом',
  facade_view_orientation_ambiguous: 'Направление вида не определено',
  facade_view_not_consistent: 'Размеры вида не сходятся с планом',
  facade_windows_no_slab: 'Нет контура плиты',
  facade_views_other_building: 'Вид относится к другому зданию',
};

/** Незнакомый код показывается как есть, а не скрывается. */
export const facadeIssueText = (code: string): string => ISSUE_LABELS[code] ?? code;
