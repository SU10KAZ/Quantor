'use client';

import {
  createCadMonolithJob,
  exportCadSlabEstimates,
  listCadMonolithVolumes,
  readCadSlabEstimate,
  type CadMonolithVolumeRead,
  type CadSlabExportRequest,
} from '@quantor/api-client';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { unwrap } from '@/lib/queries';

import { cadSummaryKey } from './queue-queries';
import { cadMonolithSheetsKey, isMonolithJobActive, MONOLITH_POLL_MS } from './monolith-queries';

export const monolithVolumesKey = (project: string) =>
  ['cad-building3d', project, 'volumes'] as const;

export function useMonolithVolumes(project: string, enabled = true) {
  return useQuery<CadMonolithVolumeRead[]>({
    enabled,
    queryKey: monolithVolumesKey(project),
    retry: false,
    refetchInterval: (q) =>
      q.state.data?.some((v) => isMonolithJobActive(v.status)) ? MONOLITH_POLL_MS : false,
    queryFn: async ({ client, queryKey }) => {
      const data = unwrap(
        await listCadMonolithVolumes({ throwOnError: true, path: { project_id: project } }),
      );
      const old = client.getQueryData<CadMonolithVolumeRead[]>(queryKey);
      const current = new Map(old?.map((v) => [v.revision_id, v.published_job_id]));
      if (
        data.some((v) => v.published_job_id && current.get(v.revision_id) !== v.published_job_id)
      ) {
        void client.invalidateQueries({ queryKey: ['cad-building3d', project, 'masks'] });
        if (old) void client.invalidateQueries({ queryKey: cadSummaryKey(project) });
      }
      return data;
    },
  });
}

export function useStartVolumes(project: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (selected: CadMonolithVolumeRead[]) => {
      const failed: string[] = [];
      for (const volume of selected) {
        try {
          await createCadMonolithJob({
            throwOnError: true,
            path: { project_id: project, revision_id: volume.revision_id },
            body: { stage_mode: 'auto_masks' },
          });
          void client.invalidateQueries({
            queryKey: cadMonolithSheetsKey(project, volume.revision_id),
          });
        } catch {
          failed.push(volume.filename);
        }
      }
      return failed;
    },
    retry: false,
    onSettled: () => client.invalidateQueries({ queryKey: monolithVolumesKey(project) }),
  });
}

export function useSlabEstimate(project: string, volume: CadMonolithVolumeRead) {
  const { revision_id, published_job_id } = volume;
  return useQuery({
    queryKey: ['cad-building3d', project, 'slab-estimate', revision_id, published_job_id],
    retry: false,
    enabled: Boolean(published_job_id),
    queryFn: async () => {
      if (!published_job_id) throw new Error('Нет публикации КР');
      const result = unwrap(
        await readCadSlabEstimate({
          throwOnError: true,
          path: { project_id: project, revision_id },
          query: { job_id: published_job_id },
        }),
      );
      if (
        result.job_id !== published_job_id ||
        result.revision_id !== revision_id ||
        result.source_sha256 !== volume.source_sha256
      )
        throw new Error('Изменилась публикация КР');
      return result;
    },
  });
}

export function useSlabExport(project: string) {
  return useMutation({
    mutationFn: async (body: CadSlabExportRequest) => {
      const data = unwrap(
        await exportCadSlabEstimates({
          path: { project_id: project },
          body,
          throwOnError: true,
          parseAs: 'blob',
        }),
      );
      const link = document.createElement('a');
      link.href = URL.createObjectURL(data);
      link.download = `slabs-preview-${project.slice(0, 8)}.xlsx`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    },
  });
}
