import type { JobStatus } from '@quantor/api-client';
import {
  hashKey,
  useIsFetching,
  useIsMutating,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryKey,
} from '@tanstack/react-query';
import { useEffect } from 'react';

import { extractCode } from '@/lib/errors';

/**
 * Итог, который считает задание, а отдаёт сервер: «Объёмы» проекта (ADR-0067) и «АР и КР» (ADR-0074).
 * Запрос по кнопке только ставит задание, дальше опрашивается его состояние.
 */

export const STORED_REPORT_POLL_MS = 2500;

export interface IStoredReportJob {
  readonly job_id: string;
  readonly status: JobStatus;
  readonly error_message: string | null;
}

export interface IStoredReportSource<TReport> {
  /** Ключ сохранённого итога в кеше запросов; он же - ключ постановки. */
  readonly reportKey: QueryKey;
  /** Ключ опроса задания; номер задания добавляется сам. */
  readonly jobKey: QueryKey;
  readonly readJob: () => Promise<IStoredReportJob | null>;
  readonly schedule: () => Promise<TReport>;
}

const isActive = (status: JobStatus): boolean => status === 'queued' || status === 'running';

/**
 * Окончательные отказы: 401, 403 и 404 (`STATUS_CODES` сервера). Клиент API отдаёт из ответа только
 * код, без HTTP-статуса. Обрыв связи, 5xx и незнакомый код сюда не входят: их опрос переживает.
 */
const FINAL_REFUSALS: ReadonlySet<string> = new Set([
  'UNAUTHENTICATED',
  'SESSION_EXPIRED',
  'PERMISSION_DENIED',
  'WORKSPACE_FORBIDDEN',
  'FEATURE_DISABLED',
  'ACCOUNT_PENDING',
  'ACCOUNT_REJECTED',
  'ACCOUNT_DISABLED',
  'NOT_FOUND',
  'WORKSPACE_NOT_FOUND',
]);

const isFinalRefusal = (error: unknown): boolean =>
  error !== null && FINAL_REFUSALS.has(extractCode(error));

/**
 * Опрос задания расчёта, пока оно активно: сам итог тяжёлый, поэтому опрашивается только
 * лёгкое состояние задания (его видит и читатель без права на задания), а итог перечитывается
 * один раз - когда задание закончилось, исчезло, сменилось другим или спрашивать о нём больше
 * нельзя. Сбой сети и сервера опрос не прерывает. В скрытой вкладке `refetchInterval` не опрашивает.
 */
const useReportJob = <TReport>(
  { reportKey, jobKey, readJob }: IStoredReportSource<TReport>,
  job: IStoredReportJob | null | undefined,
) => {
  const client = useQueryClient();
  const jobId = job && isActive(job.status) ? job.job_id : null;
  const isOver = (read: IStoredReportJob | null | undefined): boolean =>
    read !== undefined && (read === null || read.job_id !== jobId || !isActive(read.status));
  const query = useQuery({
    queryKey: [...jobKey, jobId] as const,
    enabled: jobId !== null,
    gcTime: 0,
    staleTime: 0,
    retry: false,
    queryFn: readJob,
    refetchInterval: ({ state }) =>
      isFinalRefusal(state.error) || isOver(state.data) ? false : STORED_REPORT_POLL_MS,
  });
  const finished = jobId !== null && (isFinalRefusal(query.error) || isOver(query.data));
  const reportHash = hashKey(reportKey);

  useEffect(() => {
    if (finished) {
      void client.invalidateQueries({ predicate: (item) => item.queryHash === reportHash });
    }
  }, [client, finished, jobId, reportHash]);

  return { status: query.data?.job_id === jobId ? query.data?.status : undefined, finished };
};

/**
 * Расчёт по кнопке: запрос только ставит задание. Занятость - по заданию из сохранённого итога и по
 * кешу мутаций, а не по компоненту: уход со страницы и возврат показывают идущий расчёт.
 */
export const useComputeReport = <TReport>(
  source: IStoredReportSource<TReport>,
  job: IStoredReportJob | null | undefined,
) => {
  const client = useQueryClient();
  const mutationKey = source.reportKey;
  const mutation = useMutation({
    mutationKey,
    mutationFn: source.schedule,
    onSuccess: async (data) => {
      // Чтение, начатое до постановки, не должно стереть задание из кеша.
      await client.cancelQueries({ queryKey: mutationKey, exact: true });
      client.setQueryData(mutationKey, data);
      // Доступ вернулся, а задание прежнее: его опрос, остановленный отказом, начинается заново.
      void client.resetQueries({
        queryKey: source.jobKey,
        predicate: ({ state }) => isFinalRefusal(state.error),
      });
    },
    // Связь могла оборваться, а сервер задание уже поставил.
    onError: () => client.invalidateQueries({ queryKey: mutationKey }),
  });
  const polled = useReportJob(source, job);
  const posting = useIsMutating({ mutationKey }) > 0;
  const rereading = useIsFetching({ queryKey: mutationKey, exact: true }) > 0;
  // В прежнем итоге задание остаётся активным и после конца. Занятость держится, только пока итог
  // перечитывается: не перечитался - отказ показывает экран, а кнопка свободна.
  const active = job != null && isActive(job.status) && (!polled.finished || rereading);
  const { reset } = mutation;

  // Задание всё же поставлено - отказ самого запроса больше не про этот расчёт.
  useEffect(() => {
    if (active) reset();
  }, [active, reset]);

  let phase: 'queued' | 'running' | null = null;
  if (posting) phase = 'queued';
  else if (active) phase = (polled.status ?? job.status) === 'queued' ? 'queued' : 'running';

  return { compute: () => mutation.mutate(), phase, error: mutation.error };
};
