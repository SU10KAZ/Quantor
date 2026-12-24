'use client';

import type { CadRemarkActionWrite, CadRemarkListItem } from '@quantor/api-client';
import { useState, type FC } from 'react';

import { Button } from '@/components/ui';
import { ClearableTextarea } from '@/components/ui/ClearableTextarea';
import { cadErrorText } from '@/lib/cad/errors';
import {
  REMARK_STATE_ACTIONS,
  remarkActionErrorText,
  remarkEventTitle,
  type RemarkStateAction,
} from '@/lib/cad/remark-list';
import {
  CAD_REMARK_PERMISSION,
  useCadRemarkAction,
  useCadRemarkEvents,
} from '@/lib/cad/remark-thread-queries';
import { MAX_COMMENT_LENGTH, remarkState } from '@/lib/cad/remarks';
import { formatWhen } from '@/lib/format';
import { useHasPermission } from '@/lib/session';

interface IRemarkThreadProps {
  projectId: string;
  item: CadRemarkListItem;
}

/**
 * История замечания, ответ и смена состояния - одно и то же в карточке списка и в панели листа.
 * Без права `cad.remark` остаётся только история.
 */
export const RemarkThread: FC<IRemarkThreadProps> = ({ projectId, item }) => {
  const canAct = useHasPermission(CAD_REMARK_PERMISSION);
  const events = useCadRemarkEvents(projectId, item.revision_id, item.remark_key);
  const act = useCadRemarkAction(projectId);
  const [text, setText] = useState('');
  const reply = text.trim();

  const run = (action: 'comment' | RemarkStateAction) => {
    // «Открыть снова» текст не уносит: черновик остаётся в поле.
    const sent: CadRemarkActionWrite =
      action !== 'reopen' && reply !== '' ? { action, text: reply } : { action };
    act.mutate(
      { item, body: sent },
      {
        onSuccess: () => {
          if (action !== 'reopen') setText('');
        },
      },
    );
  };

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-4)]">
      {events.isPending && (
        <p role="status" className="text-xs text-muted">
          Загрузка истории…
        </p>
      )}
      {events.isError && (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-[var(--s-3)] text-xs text-danger"
        >
          <span>Не удалось загрузить историю. {cadErrorText(events.error)}</span>
          <Button compact onClick={() => void events.refetch()} className="max-md:h-[44px]">
            Повторить
          </Button>
        </div>
      )}
      {events.data?.length === 0 && <p className="text-xs text-muted">Ответов пока нет.</p>}
      {events.data && events.data.length > 0 && (
        <ol aria-label="История замечания" className="m-0 flex list-none flex-col gap-3 p-0">
          {events.data.map((event) => (
            <li key={event.id} className="min-w-0 text-xs [overflow-wrap:anywhere]">
              <span className="font-medium">{remarkEventTitle(event)}</span>{' '}
              <span className="text-muted">{formatWhen(event.created_at)}</span>
              {event.kind !== 'assigned' && event.text && (
                <span className="block whitespace-pre-wrap">{event.text}</span>
              )}
            </li>
          ))}
        </ol>
      )}

      {canAct && (
        <form
          className="flex min-w-0 flex-col gap-[var(--s-3)]"
          onSubmit={(event) => {
            event.preventDefault();
            if (reply !== '' && !act.isPending) run('comment');
          }}
        >
          <ClearableTextarea
            label="Ответ"
            placeholder="Ответ"
            maxLength={MAX_COMMENT_LENGTH}
            value={text}
            readOnly={act.isPending}
            onChange={(event) => setText(event.target.value)}
            onClear={() => setText('')}
            wrapperClassName="w-full"
          />
          <div className="flex flex-wrap gap-[var(--s-3)]">
            {REMARK_STATE_ACTIONS[remarkState(item)].map(({ action, label }, index) => (
              <Button
                key={action}
                type="button"
                variant={index === 0 ? 'primary' : 'default'}
                disabled={act.isPending}
                onClick={() => run(action)}
                className="max-md:h-[44px]"
              >
                {label}
              </Button>
            ))}
            <Button
              type="submit"
              disabled={act.isPending || reply === ''}
              className="max-md:h-[44px]"
            >
              Ответить
            </Button>
          </div>
          {act.isError && (
            <p role="alert" className="text-xs text-danger">
              {remarkActionErrorText(act.error)}
            </p>
          )}
        </form>
      )}
    </div>
  );
};
