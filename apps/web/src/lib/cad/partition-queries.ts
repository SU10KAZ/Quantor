import type { QueryClient } from '@tanstack/react-query';

import { building3dKeys } from './building3d-queries';

/** Зоны относятся к ревизии, ответ о высоте может относиться ко всему проекту. */
export const invalidatePartitionData = (
  client: QueryClient,
  projectId: string,
  revisionId?: string,
): Promise<unknown> => {
  const scope = revisionId ? [projectId, revisionId] : [projectId];
  return Promise.all([
    client.invalidateQueries({ queryKey: ['cad-constructions', ...scope] }),
    client.invalidateQueries({ queryKey: ['cad-floor3d', ...scope] }),
    client.invalidateQueries({ queryKey: building3dKeys.projectWalls(projectId) }),
  ]);
};
