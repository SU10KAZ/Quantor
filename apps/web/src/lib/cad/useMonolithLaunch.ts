'use client';

import { useQueryClient } from '@tanstack/react-query';

import { cadErrorText } from '@/lib/cad/errors';
import { monolithLaunch } from '@/lib/cad/monolith-launch';
import {
  cadMonolithSheetsKey,
  useCadMonolithSheets,
  useCreateCadMonolithJob,
} from '@/lib/cad/monolith-queries';
import { monolithVolumesKey } from '@/lib/cad/monolith-volumes';
import { extractMessage } from '@/lib/errors';
import { useHasPermission } from '@/lib/session';

/** Запуск масок КР всего тома: один хук для страницы проекта и открытого листа. */
export const useMonolithLaunch = (projectId: string, revisionId: string) => {
  const client = useQueryClient();
  const report = useCadMonolithSheets(projectId, revisionId);
  const canLaunch = useHasPermission('document.upload');
  const create = useCreateCadMonolithJob(projectId, revisionId);
  const launch = report.data ? monolithLaunch(report.data, canLaunch) : null;

  const start = () => {
    if (!launch || launch.blocked || create.isPending) return;
    create.mutate(launch.body, {
      onSettled: () => {
        void client.invalidateQueries({ queryKey: monolithVolumesKey(projectId) });
        // После отказа состояние тома могло измениться в другой вкладке.
        void client.invalidateQueries({ queryKey: cadMonolithSheetsKey(projectId, revisionId) });
      },
    });
  };

  return {
    launch,
    report: report.data ?? null,
    loading: report.isPending,
    failed: report.isError,
    refetch: () => void report.refetch(),
    start,
    pending: create.isPending,
    // Отказ запуска сервер объясняет точнее, чем общий текст кода.
    error: create.isError ? (extractMessage(create.error) ?? cadErrorText(create.error)) : null,
  };
};
