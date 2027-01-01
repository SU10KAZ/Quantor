'use client';

/**
 * Коллизии АР и КР (ADR-0080, флаг `cad.clashes`): сохранённый отчёт, выгрузки и решения человека.
 * Оптимистичных изменений нет: после решения отчёт перечитывается с сервера.
 */

import {
  readCadClashes,
  type ClashItemRead,
  type ClashReportRead,
  type ClashType,
} from '@quantor/api-client';
import { client } from '@quantor/api-client/client';
import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from '@tanstack/react-query';

import { env } from '@/lib/env';
import { unwrap } from '@/lib/queries';

import { cadProjectRemarksKey } from './remark-cache';

export const CLASHES_FEATURE = 'cad.clashes';

type Features = Readonly<Record<string, boolean | undefined>>;

export const isClashesEnabled = (features: Features): boolean => features[CLASHES_FEATURE] === true;

/** Подписи совпадают с выгрузкой HTML. */
export const CLASH_TYPE_LABELS: Readonly<Record<ClashType, string>> = {
  MONOLITH_CONCRETE_OFFSET: 'Монолит АР и КР не совпадает',
  MASONRY_IN_KR_CONCRETE: 'Кладка в бетоне КР',
  MASONRY_UNSUPPORTED: 'Кладка без опоры в КР',
  AXIS_OFFSET: 'Смещение оси',
  LEVEL_OR_SLAB_THICKNESS_MISMATCH: 'Отметка или толщина плиты не совпадает',
  KR_OLDER_THAN_AR: 'Лист КР старше листа АР',
  DOOR_IN_KR_CONCRETE: 'Дверь в бетоне КР',
  DOOR_OPENING_MISMATCH: 'Размеры дверного проёма не совпадают',
  SHAFT_BLOCKED_BY_SLAB: 'Шахта перекрыта плитой',
  SHAFT_VERTICAL_DISCONTINUITY: 'Шахта прерывается по высоте',
  STAIR_OPENING_MISMATCH: 'Лестница не вписана в вырез плиты',
  OPENING_LEVEL_MISMATCH: 'Отметки проёма не совпадают',
};

const number = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 3 });

/**
 * Измеренное значение и допуск; `null` - расчёт его не дал. Перекрытие шахты расчёт отдаёт в м²
 * с порогом меньше единицы, остальное - в мм: то же правило в выгрузке HTML.
 */
export const clashMeasured = (clash: ClashItemRead): string | null => {
  if (typeof clash.measured_value !== 'number') return null;
  const limit = clash.tolerance_value ?? null;
  const area = clash.clash_type === 'SHAFT_BLOCKED_BY_SLAB' && limit !== null && limit < 1;
  const unit = area ? 'м²' : 'мм';
  const measured = `${number.format(clash.measured_value)} ${unit}`;
  return limit === null
    ? `${measured}, допуск не задан`
    : `${measured} при допуске ${number.format(limit)} ${unit}`;
};

export const cadClashesKey = (projectId: string) => ['cad-clashes', projectId] as const;

/** Последний сохранённый отчёт. 404 - сверку ещё не считали. */
export const useCadClashes = (
  projectId: string,
  enabled: boolean,
): UseQueryResult<ClashReportRead> =>
  useQuery({
    queryKey: cadClashesKey(projectId),
    enabled,
    queryFn: async () =>
      unwrap(await readCadClashes({ throwOnError: true, path: { project_id: projectId } })),
  });

/* ------------------------------------------------------------------ скачивание */

const clashesUrl = (projectId: string, format: 'html' | 'xlsx' | 'bcfzip'): string =>
  `${env.apiBaseUrl}/api/v1/projects/${encodeURIComponent(projectId)}/cad/clashes/${format}`;

export const clashesHtmlUrl = (projectId: string): string => clashesUrl(projectId, 'html');
export const clashesXlsxUrl = (projectId: string): string => clashesUrl(projectId, 'xlsx');
export const clashesBcfUrl = (projectId: string): string => clashesUrl(projectId, 'bcfzip');

export const clashDownloads = (projectId: string) => [
  { label: 'HTML', href: clashesHtmlUrl(projectId) },
  { label: 'XLSX', href: clashesXlsxUrl(projectId) },
  { label: 'BCF 2.1', href: clashesBcfUrl(projectId) },
];

/* --------------------------------------------------------------------- решения */

/** Ответ маршрутов решения. После генерации клиента заменить типом из OpenAPI. */
export interface IClashDecision {
  readonly clash_fingerprint: string;
  readonly state: 'draft' | 'promoted' | 'dismissed';
  readonly dismiss_reason?: string | null;
  readonly remark_key?: string | null;
}

export interface IDismissClashInput {
  readonly fingerprint: string;
  readonly reason: string;
}

/** Создать замечание по коллизии. Аргумент - `clash_fingerprint`. */
export const usePromoteClash = (
  projectId: string,
): UseMutationResult<IClashDecision, unknown, string> => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (fingerprint) =>
      unwrap(
        await client.post<{ 200: IClashDecision }, unknown, true>({
          throwOnError: true,
          url: '/api/v1/projects/{project_id}/cad/clashes/{fingerprint}/promote',
          path: { project_id: projectId, fingerprint },
        }),
      ),
    // Ждём перечитанный отчёт: до него кнопка занята и второго замечания не создаст.
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: cadClashesKey(projectId) }),
        queryClient.invalidateQueries({ queryKey: cadProjectRemarksKey(projectId) }),
      ]),
  });
};

/** Отклонить коллизию как ложное срабатывание. */
export const useDismissClash = (
  projectId: string,
): UseMutationResult<IClashDecision, unknown, IDismissClashInput> => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ fingerprint, reason }) =>
      unwrap(
        await client.post<{ 200: IClashDecision }, unknown, true>({
          throwOnError: true,
          url: '/api/v1/projects/{project_id}/cad/clashes/{fingerprint}/dismiss',
          path: { project_id: projectId, fingerprint },
          body: { reason },
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: cadClashesKey(projectId) }),
  });
};
