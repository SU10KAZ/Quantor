'use client';

import type { CadRemarkListItem } from '@quantor/api-client';
import type { FC } from 'react';

import { Disclosure } from '@/components/projects/building3d/shell/Disclosure';
import { Button, ButtonLink } from '@/components/ui';
import { remarkState, remarkTypeLabel } from '@/lib/cad/remarks';
import { sheetPosition, workspaceCadHref } from '@/lib/cad/workspace-url';
import { formatWhen } from '@/lib/format';
import { useSheets } from '@/lib/queries';

import { RemarkAssignee } from './RemarkAssignee';
import { RemarkPlace } from './RemarkPlace';
import { RemarkProperty } from './RemarkProperty';
import { RemarkStateTag } from './RemarkStateTag';
import { RemarkThread } from './RemarkThread';

interface IRemarkCardProps {
  projectId: string;
  item: CadRemarkListItem;
}

interface ICardProps extends IRemarkCardProps {
  /** Этаж, а если он не определён - документ и лист. */
  place: string;
  /** Черновик ответа хранит экран: выбор другого замечания его не стирает. */
  draft?: string;
  onDraftChange?: (text: string) => void;
}

const OPEN_SHEET = 'ml-auto max-lg:h-[44px]';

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
      <Button disabled className={OPEN_SHEET}>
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
      className={OPEN_SHEET}
    >
      Открыть на листе
    </ButtonLink>
  );
};

/** Выбранное замечание: место на листе и панель со свойствами, перепиской и действиями. */
export const RemarkCard: FC<ICardProps> = ({ projectId, item, place, draft, onDraftChange }) => {
  const state = remarkState(item);
  const sheet = `${item.document}, ${item.sheet_label}`;
  const carried = item.carried && state === 'open';

  return (
    <article
      aria-label="Замечание"
      className="touch-scope flex min-w-0 flex-col max-md:flex-1 xl:h-full xl:flex-row"
    >
      <div className="flex min-w-0 flex-col gap-[var(--s-4)] bg-canvas-well p-[var(--s-5)] xl:min-h-0 xl:flex-1">
        <RemarkPlace
          revisionId={item.revision_id}
          pageIndex={item.page_index}
          bbox={item.bbox_pt}
          state={state}
          label={sheet}
        />
        <div className="flex flex-wrap items-center gap-[var(--s-4)] rounded-[var(--radius-sm)] bg-surface px-[var(--s-5)] py-[var(--s-3)]">
          <span className="min-w-0 text-sm [overflow-wrap:anywhere]">
            {place !== sheet && <span className="block font-semibold">{place}</span>}
            <span className={place === sheet ? 'font-semibold' : 'text-xs text-muted'}>
              {sheet}
            </span>
          </span>
          <OpenOnSheet projectId={projectId} item={item} />
        </div>
      </div>

      <div className="flex min-w-0 flex-col gap-[var(--s-4)] bg-surface p-[var(--s-5)] max-md:flex-1 xl:w-[380px] xl:flex-none xl:overflow-y-auto xl:overscroll-contain xl:border-l xl:border-border">
        <div>
          <RemarkStateTag state={state} />
        </div>
        <h3 className="text-md font-semibold whitespace-pre-wrap [overflow-wrap:anywhere]">
          {item.comment || remarkTypeLabel(item.type)}
        </h3>
        {(item.fixed_at || carried) && (
          <p className="text-sm text-muted [overflow-wrap:anywhere]">
            {item.fixed_at
              ? `Исправлено ${formatWhen(item.fixed_at)}${item.fixed_by_name ? `, ${item.fixed_by_name}` : ''}`
              : 'С прежнего расчёта - сверьте участок'}
          </p>
        )}
        <RemarkThread
          projectId={projectId}
          item={item}
          draft={draft}
          onDraftChange={onDraftChange}
          details={
            <div className="text-sm">
              <RemarkAssignee projectId={projectId} item={item} />
              <Disclosure title="Подробности">
                <dl className="m-0">
                  <RemarkProperty name="Тип">{remarkTypeLabel(item.type)}</RemarkProperty>
                  <RemarkProperty name="Автор">{item.reviewer || 'Без имени'}</RemarkProperty>
                  <RemarkProperty name="Создано">{formatWhen(item.created_at)}</RemarkProperty>
                  <RemarkProperty name="Изменено">{formatWhen(changedAt(item))}</RemarkProperty>
                </dl>
              </Disclosure>
            </div>
          }
        />
      </div>
    </article>
  );
};
