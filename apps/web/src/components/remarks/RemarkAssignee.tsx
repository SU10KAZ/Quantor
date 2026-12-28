'use client';

import type { CadRemarkListItem } from '@quantor/api-client';
import type { FC } from 'react';

import { Button } from '@/components/ui';
import { cadErrorText } from '@/lib/cad/errors';
import { remarkActionErrorText } from '@/lib/cad/remark-list';
import {
  CAD_REMARK_PERMISSION,
  useCadRemarkAction,
  useCadRemarkAssignees,
} from '@/lib/cad/remark-thread-queries';
import { useHasPermission } from '@/lib/session';

interface IRemarkAssigneeProps {
  projectId: string;
  item: CadRemarkListItem;
}

/** Исполнитель: выбор - у роли с правом `cad.remark`, остальным только имя. */
export const RemarkAssignee: FC<IRemarkAssigneeProps> = ({ projectId, item }) => {
  const canAct = useHasPermission(CAD_REMARK_PERMISSION);
  const assignees = useCadRemarkAssignees(projectId, canAct);
  const act = useCadRemarkAction(projectId);
  const current = item.assignee;

  if (!canAct) {
    return <p className="py-[var(--s-3)]">Исполнитель: {current?.name ?? 'Без исполнителя'}</p>;
  }

  const people = assignees.data ?? [];
  // Выбывший участник остаётся исполнителем: без своей строки выбор показал бы другого.
  const options =
    current && !people.some((person) => person.id === current.id) ? [current, ...people] : people;

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-2)] py-[var(--s-3)]">
      <label className="flex flex-wrap items-center justify-between gap-x-[var(--s-5)] gap-y-[var(--s-2)]">
        <span className="text-muted">Исполнитель</span>
        <select
          // Пока запрос идёт, виден выбранный, а не прежний.
          value={(act.isPending ? act.variables.body.assignee_id : current?.id) ?? ''}
          disabled={act.isPending || assignees.isPending}
          onChange={(event) =>
            act.mutate({
              item,
              body: { action: 'assign', assignee_id: event.target.value || null },
            })
          }
          className="h-[var(--h-ctl)] max-w-full min-w-0 flex-1 basis-[160px] rounded-[var(--radius-sm)] border border-border-control bg-surface px-[var(--s-4)] text-base text-text max-lg:h-[44px] lg:text-sm"
        >
          <option value="">Без исполнителя</option>
          {options.map((person) => (
            <option key={person.id} value={person.id}>
              {person.name}
            </option>
          ))}
        </select>
      </label>
      {assignees.isError && (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-[var(--s-3)] text-xs text-danger"
        >
          <span>Не удалось загрузить участников. {cadErrorText(assignees.error)}</span>
          <Button compact onClick={() => void assignees.refetch()} className="max-md:h-[44px]">
            Повторить
          </Button>
        </div>
      )}
      {act.isError && (
        <p role="alert" className="text-xs text-danger">
          {remarkActionErrorText(act.error)}
        </p>
      )}
    </div>
  );
};
