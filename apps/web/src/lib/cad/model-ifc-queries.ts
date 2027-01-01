'use client';

import {
  createCadModelIfc,
  downloadCadModelIfc,
  downloadCadModelIfcReport,
  readCadModelIfc,
  type CadModelIfcRead,
} from '@quantor/api-client';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { unwrap, useFeatures } from '@/lib/queries';

/** Выгрузка модели «Здания» в IFC (ADR-0071): постановка, опрос состояния и скачивание файла. */

export const MODEL_IFC_POLL_MS = 2500;

const modelIfcKey = (projectId: string) => ['cad-model-ifc', projectId] as const;

export const isModelIfcActive = (data: CadModelIfcRead | null | undefined): boolean =>
  data?.status === 'queued' || data?.status === 'running';

export const isModelIfcVerificationActive = (data: CadModelIfcRead | null | undefined): boolean =>
  data?.file?.verification?.status === 'queued' || data?.file?.verification?.status === 'running';

/** Выгрузка закрыта своим выключателем поверх «PDF → CAD»; сервер проверяет оба. */
export const useModelIfcEnabled = (): boolean => {
  const features = useFeatures();
  return features['cad.export'] === true && features['cad.ifc_export'] === true;
};

export const useModelIfc = (projectId: string) =>
  useQuery({
    queryKey: modelIfcKey(projectId),
    queryFn: async () =>
      unwrap(await readCadModelIfc({ throwOnError: true, path: { project_id: projectId } })),
    // Возврат на экран не перечитывает свежий ответ; ход задания обновляет опрос ниже.
    staleTime: 30_000,
    refetchInterval: ({ state }) =>
      isModelIfcActive(state.data) || isModelIfcVerificationActive(state.data)
        ? MODEL_IFC_POLL_MS
        : false,
  });

export const useCreateModelIfc = (projectId: string) => {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async () =>
      unwrap(await createCadModelIfc({ throwOnError: true, path: { project_id: projectId } })),
    onSuccess: async (data) => {
      await client.cancelQueries({ queryKey: modelIfcKey(projectId) });
      client.setQueryData(modelIfcKey(projectId), data);
    },
    // Связь могла оборваться, а сервер задание уже поставил.
    onError: () => client.invalidateQueries({ queryKey: modelIfcKey(projectId) }),
  });
};

const downloadBlob = (data: Blob, filename: string): void => {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(data);
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
};

export const useDownloadModelIfc = (projectId: string) =>
  useMutation({
    mutationFn: async (jobId: string) => {
      const data = unwrap(
        await downloadCadModelIfc({
          throwOnError: true,
          parseAs: 'blob',
          path: { project_id: projectId, job_id: jobId },
        }),
      );
      downloadBlob(data, `quantor-model-${projectId.slice(0, 8)}.ifc`);
    },
  });

export const useDownloadModelIfcReport = (projectId: string) =>
  useMutation({
    mutationFn: async (jobId: string) => {
      const data = unwrap(
        await downloadCadModelIfcReport({
          throwOnError: true,
          parseAs: 'blob',
          path: { project_id: projectId, job_id: jobId },
        }),
      );
      downloadBlob(data, `quantor-ifc-report-${projectId.slice(0, 8)}.html`);
    },
  });
