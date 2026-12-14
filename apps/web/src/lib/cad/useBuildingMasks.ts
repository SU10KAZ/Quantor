'use client';

import { readCadBuildingMasks } from '@quantor/api-client';
import { useQuery } from '@tanstack/react-query';

import { unwrap } from '@/lib/queries';

export const useBuildingMasks = (projectId: string, enabled: boolean) =>
  useQuery({
    queryKey: ['cad-building3d', projectId, 'masks'],
    enabled,
    retry: false,
    queryFn: async () => {
      const result = unwrap(
        await readCadBuildingMasks({ throwOnError: true, path: { project_id: projectId } }),
      );
      if (result.project_id !== projectId) throw new Error('Срез другого проекта');
      return result;
    },
  });
