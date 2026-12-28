'use client';

import type { CadRemarkActionWrite, CadRemarkListItem } from '@quantor/api-client';
import { useState, type FC, type FormEvent, type ReactNode } from 'react';

import { Button, cx } from '@/components/ui';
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

import { RemarkPerson } from './RemarkPerson';

interface IRemarkThreadProps {
  projectId: string;
  item: CadRemarkListItem;
  /**
   * Свойства замечания для карточки на странице «Замечания»: тогда переписка под ними, а поле ответа
   * с действиями - внизу карточки. Без них (панель листа) порядок прежний.
   */
  details?: ReactNode;
  /** Черновик ответа у родителя: переживает смену карточки. Без него текст живёт здесь. */
  draft?: string;
  onDraftChange?: (text: string) => void;
}

/**
 * История замечания, ответ и смена состояния - одно и то же в карточке списка и в панели листа.
 * Без права `cad.remark` остаётся только история.
 */
export const RemarkThread: FC<IRemarkThreadProps> = ({
  projectId,
  item,
  details,
  draft,
  onDraftChange,
}) => {
  const canAct = useHasPermission(CAD_REMARK_PERMISSION);
  const events = useCadRemarkEvents(projectId, item.revision_id, item.remark_key);
  const act = useCadRemarkAction(projectId);
  const [own, setOwn] = useState('');
  const text = draft ?? own;
  const setText = onDraftChange ?? setOwn;
  const reply = text.trim();

  const run = (action: 'comment' | RemarkStateAction) => {
    // «Открыть снова» текст не уносит: черновик остаётся в поле.
    const sent: CadRemarkActionWrite =
      action !== 'reopen' && reply !== '' ? { action, text: reply } : { action };
    // Промис, а не `onSuccess` вызова: тот молчит, если до ответа выбрали другое замечание.
    act.mutateAsync({ item, body: sent }).then(
      () => {
        if (action !== 'reopen') setText('');
      },
      // Отказ показывает `act.isError`.
      () => undefined,
    );
  };

  const card = details !== undefined;

  const history = (
    <>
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
        <ol
          aria-label="История замечания"
          className={cx('m-0 flex list-none flex-col p-0', card ? 'gap-[var(--s-4)]' : 'gap-3')}
        >
          {events.data.map((event) => (
            <li
              key={event.id}
              className={cx(
                'min-w-0 [overflow-wrap:anywhere]',
                card ? 'flex gap-[var(--s-3)] text-sm' : 'text-xs',
              )}
            >
              {card && <RemarkPerson name={event.author_name} />}
              <div className="min-w-0">
                <span className="font-medium">{remarkEventTitle(event)}</span>{' '}
                <span className={cx('text-muted', card && 'text-xs')}>
                  {formatWhen(event.created_at)}
                </span>
                {event.kind !== 'assigned' && event.text && (
                  <span className="block whitespace-pre-wrap">{event.text}</span>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}
    </>
  );

  const field = (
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
  );

  const stateButtons = REMARK_STATE_ACTIONS[remarkState(item)].map(({ action, label }, index) => (
    <Button
      key={action}
      type="button"
      variant={index === 0 ? 'primary' : 'default'}
      disabled={act.isPending}
      onClick={() => run(action)}
      className="max-lg:h-[44px]"
    >
      {label}
    </Button>
  ));

  const send = (
    <Button type="submit" disabled={act.isPending || reply === ''} className="max-lg:h-[44px]">
      Ответить
    </Button>
  );

  const failure = act.isError && (
    <p role="alert" className="text-xs text-danger">
      {remarkActionErrorText(act.error)}
    </p>
  );

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (reply !== '' && !act.isPending) run('comment');
  };

  if (card) {
    return (
      <div className="flex min-w-0 flex-1 flex-col gap-[var(--s-5)]">
        {details}
        {history}
        {canAct && (
          <form className="mt-auto flex min-w-0 flex-col gap-[var(--s-3)]" onSubmit={submit}>
            {field}
            {failure}
            <div className="flex flex-wrap gap-[var(--s-3)]">
              {stateButtons.slice(0, 1)}
              {send}
              {stateButtons.slice(1)}
            </div>
          </form>
        )}
      </div>
    );
  }

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-4)]">
      {history}
      {canAct && (
        <form className="flex min-w-0 flex-col gap-[var(--s-3)]" onSubmit={submit}>
          {field}
          <div className="flex flex-wrap gap-[var(--s-3)]">
            {stateButtons}
            {send}
          </div>
          {failure}
        </form>
      )}
    </div>
  );
};
