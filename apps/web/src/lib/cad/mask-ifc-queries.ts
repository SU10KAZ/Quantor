'use client';

import {
  createCadMaskIfc,
  downloadCadMaskIfc,
  downloadCadMaskIfcReport,
  readCadMaskIfc,
  type CadMaskIfcFileRead,
  type CadMaskIfcRead,
} from '@quantor/api-client';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { unwrap } from '@/lib/queries';

import type { SheetFrame } from './sheet-building';

/**
 * Черновая выгрузка тома КР по маскам в IFC: постановка, опрос состояния и скачивание файла.
 * Две системы координат одного тома - две независимые выгрузки. От выгрузки принятой модели
 * (`model-ifc-queries`) они отделены; выключатели у них общие.
 */

export const MASK_IFC_POLL_MS = 2500;

const maskIfcKey = (projectId: string, revisionId: string, frame: SheetFrame) =>
  ['cad-mask-ifc', projectId, revisionId, frame] as const;

export const isMaskIfcActive = (data: CadMaskIfcRead | null | undefined): boolean =>
  data?.status === 'queued' || data?.status === 'running';

export const isMaskIfcVerificationActive = (data: CadMaskIfcRead | null | undefined): boolean =>
  data?.file?.verification?.status === 'queued' || data?.file?.verification?.status === 'running';

export const useMaskIfc = (projectId: string, revisionId: string, frame: SheetFrame) =>
  useQuery({
    queryKey: maskIfcKey(projectId, revisionId, frame),
    queryFn: async () =>
      unwrap(
        await readCadMaskIfc({
          throwOnError: true,
          path: { project_id: projectId },
          query: { revision_id: revisionId, frame },
        }),
      ),
    // Возврат на экран не перечитывает свежий ответ; ход задания обновляет опрос ниже.
    staleTime: 30_000,
    refetchInterval: ({ state }) =>
      isMaskIfcActive(state.data) || isMaskIfcVerificationActive(state.data)
        ? MASK_IFC_POLL_MS
        : false,
  });

export const useCreateMaskIfc = (projectId: string, revisionId: string, frame: SheetFrame) => {
  const client = useQueryClient();
  const queryKey = maskIfcKey(projectId, revisionId, frame);
  return useMutation({
    mutationFn: async () =>
      unwrap(
        await createCadMaskIfc({
          throwOnError: true,
          path: { project_id: projectId },
          body: { revision_id: revisionId, frame },
        }),
      ),
    onSuccess: async (data) => {
      await client.cancelQueries({ queryKey });
      client.setQueryData(queryKey, data);
    },
    // Связь могла оборваться, а сервер задание уже поставил.
    onError: () => client.invalidateQueries({ queryKey }),
  });
};

/** Имя скачанного файла. Пометка впереди: конец длинного имени на экране обрезается. */
export const maskIfcFileName = ({ filename, frame }: CadMaskIfcFileRead['report']): string => {
  const axes = frame === 'volume' ? ', свои оси' : '';
  return `Предварительно, не принято — ${filename.replace(/\.pdf$/i, '')}${axes}.ifc`;
};

const downloadBlob = (data: Blob, filename: string): void => {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(data);
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
};

export const useDownloadMaskIfc = (projectId: string) =>
  useMutation({
    mutationFn: async (file: CadMaskIfcFileRead) => {
      const data = unwrap(
        await downloadCadMaskIfc({
          throwOnError: true,
          parseAs: 'blob',
          path: { project_id: projectId, job_id: file.job_id },
        }),
      );
      downloadBlob(data, maskIfcFileName(file.report));
    },
  });

export const useDownloadMaskIfcReport = (projectId: string) =>
  useMutation({
    mutationFn: async (jobId: string) => {
      const data = unwrap(
        await downloadCadMaskIfcReport({
          throwOnError: true,
          parseAs: 'blob',
          path: { project_id: projectId, job_id: jobId },
        }),
      );
      downloadBlob(data, `quantor-ifc-report-${projectId.slice(0, 8)}.html`);
    },
  });
