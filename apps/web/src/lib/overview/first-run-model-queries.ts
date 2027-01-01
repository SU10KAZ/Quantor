'use client';

import { useQueryClient } from '@tanstack/react-query';
import { useMemo, useRef, useState } from 'react';

import { useMonolithVolumes, useStartVolumes } from '@/lib/cad/monolith-volumes';
import { cadSummaryKey } from '@/lib/cad/queue-queries';

import { modelView, type IModelView } from './first-run-model';

export interface IProjectModel {
  /** `null` - состояние томов ещё не пришло или не пришло вовсе. */
  readonly view: IModelView | null;
  readonly pending: boolean;
  /** Последний запрос не удался: показанное могло устареть. */
  readonly failed: boolean;
  readonly refreshing: boolean;
  readonly starting: boolean;
  /** Почему запуск не состоялся или состоялся не полностью. */
  readonly problem: string | null;
  readonly start: () => void;
  readonly refresh: () => void;
}

/**
 * Состояние томов КР и запуск новых. Живёт в развилке «Обзора»: смена первого запуска на сводку
 * посреди отправки не снимает блокировку кнопки.
 */
export const useProjectModel = (projectId: string, enabled: boolean): IProjectModel => {
  const client = useQueryClient();
  const query = useMonolithVolumes(projectId, enabled);
  const { mutateAsync } = useStartVolumes(projectId);
  const view = useMemo(() => (query.data ? modelView(query.data) : null), [query.data]);
  // Второе нажатие приходит раньше, чем кнопка успевает отключиться.
  const locked = useRef(false);
  const [starting, setStarting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const launch = async (shown: ReadonlySet<string>): Promise<string | null> => {
    // Пока страница стояла открытой, том могли запустить в другой вкладке: список перечитываем.
    const latest = await query.refetch();
    if (!latest.isSuccess) return 'Не удалось проверить состояние томов. Ничего не запущено';
    const selected = modelView(latest.data).fresh.filter((volume) => shown.has(volume.revision_id));
    if (selected.length === 0) return 'Эти тома уже запущены или изменились';
    const failed = await mutateAsync(selected);
    return failed.length > 0 ? `Не удалось запустить: ${failed.join(', ')}` : null;
  };

  const start = (): void => {
    if (locked.current || view === null || view.fresh.length === 0) return;
    locked.current = true;
    setStarting(true);
    setProblem(null);
    void launch(new Set(view.fresh.map((volume) => volume.revision_id)))
      .catch(() => 'Не удалось запустить работу. Обновите состояние томов')
      .then((message) => {
        locked.current = false;
        setStarting(false);
        setProblem(message);
        void client.invalidateQueries({ queryKey: cadSummaryKey(projectId) });
      });
  };

  return {
    view,
    pending: query.isPending,
    failed: query.isError,
    refreshing: query.isFetching,
    starting,
    problem,
    start,
    refresh: () => void query.refetch(),
  };
};
