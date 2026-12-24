'use client';

import type { CadRemarkListItem } from '@quantor/api-client';
import type { FC } from 'react';

import { Button, ButtonLink } from '@/components/ui';
import { remarkState, remarkTypeLabel } from '@/lib/cad/remarks';
import { sheetPosition, workspaceCadHref } from '@/lib/cad/workspace-url';
import { formatWhen } from '@/lib/format';
import { useSheets } from '@/lib/queries';

import { RemarkAssignee } from './RemarkAssignee';
import { RemarkStateTag } from './RemarkStateTag';
import { RemarkThread } from './RemarkThread';

interface IRemarkCardProps {
  projectId: string;
  item: CadRemarkListItem;
}

/** Правка самого замечания или событие нити - что позже. */
const changedAt = ({ updated_at, last_event_at }: CadRemarkListItem): string =>
  last_event_at !== null && Date.parse(last_event_at) > Date.parse(updated_at)
    ? last_event_at
    : updated_at;

/** «Открыть на листе». Позиция листа в адресе берётся из списка листов ревизии замечания. */
const OpenOnSheet: FC<IRemarkCardProps> = ({ projectId, item }) => {
  const sheets = useSheets(item.revision_id);
  if (sheets.isPending) {
    return (
      <Button disabled className="self-start max-md:h-[44px]">
        Открыть на листе
      </Button>
    );
  }
  // Закрытое может принадлежать прежнему прогону: тогда задание не называем, открывается
  // действующий вид листа (признака «строка показываемого прогона» в ответе нет).
  const closed = item.status === 'resolved';
  return (
    <ButtonLink
      href={workspaceCadHref(projectId, {
        revision: item.revision_id,
        position: sheetPosition(sheets.data?.items ?? [], item.page_index) ?? item.page_index + 1,
        job: closed ? null : item.job_id,
        view: item.view,
        side: 'remarks',
        remark: item.remark_key,
      })}
      className="self-start max-md:h-[44px]"
    >
      Открыть на листе
    </ButtonLink>
  );
};

export const RemarkCard: FC<IRemarkCardProps> = ({ projectId, item }) => (
  <article
    aria-label="Замечание"
    className="flex min-w-0 flex-col gap-[var(--s-5)] rounded-[var(--radius-md)] border border-border-strong bg-surface p-[var(--s-5)]"
  >
    <header className="flex min-w-0 flex-col gap-[var(--s-3)]">
      <div className="flex flex-wrap items-center gap-[var(--s-4)]">
        <RemarkStateTag state={remarkState(item)} />
        <span className="min-w-0 text-xs text-muted [overflow-wrap:anywhere]">
          {item.document} · {item.sheet_label}
        </span>
      </div>
      <h2 className="text-base font-medium">{remarkTypeLabel(item.type)}</h2>
      {item.comment && (
        <p className="text-sm whitespace-pre-wrap [overflow-wrap:anywhere]">{item.comment}</p>
      )}
      {item.carried && item.status === 'open' && (
        <p className="text-xs text-muted">С прежнего прогона - сверьте участок</p>
      )}
    </header>

    <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-[var(--s-5)] gap-y-[var(--s-2)] text-xs">
      <dt className="text-muted">Автор</dt>
      <dd className="m-0 [overflow-wrap:anywhere]">{item.reviewer || 'Без имени'}</dd>
      <dt className="text-muted">Создано</dt>
      <dd className="m-0">{formatWhen(item.created_at)}</dd>
      <dt className="text-muted">Изменено</dt>
      <dd className="m-0">{formatWhen(changedAt(item))}</dd>
      {item.fixed_at && (
        <>
          <dt className="text-muted">Исправлено</dt>
          <dd className="m-0 [overflow-wrap:anywhere]">
            {formatWhen(item.fixed_at)}
            {item.fixed_by_name ? `, ${item.fixed_by_name}` : ''}
          </dd>
        </>
      )}
    </dl>

    <RemarkAssignee projectId={projectId} item={item} />
    <OpenOnSheet projectId={projectId} item={item} />
    <RemarkThread projectId={projectId} item={item} />
  </article>
);
