'use client';

import type { CadRemarkListItem } from '@quantor/api-client';
import { useEffect, useRef, useState, type FC } from 'react';

import { RemarkStateTag } from '@/components/remarks/RemarkStateTag';
import { RemarkThread } from '@/components/remarks/RemarkThread';
import { Button, cx } from '@/components/ui';
import {
  REMARK_STATUS_LABELS,
  remarkState,
  remarkTypeLabel,
  type IRemark,
  type RemarkStatus,
} from '@/lib/cad/remarks';

interface ICadRemarkItemProps {
  number: number;
  remark: IRemark;
  projectId: string;
  /** Исполнитель, отметка и ответы из общего списка; `null` - строки в нём нет. */
  thread: CadRemarkListItem | null;
  active: boolean;
  onActivate: () => void;
  onStatusChange: (status: RemarkStatus) => void;
  /** Подвести камеру к участку; `null` - недоступно. */
  onFocus: (() => void) | null;
  onDelete: () => void;
  /** Роль может менять статус и удалять; `false` - статус показан текстом. */
  canRemark?: boolean;
}

/** Строка списка замечаний: номер, тип, комментарий, статус, ответы, «К участку», удаление. */
export const CadRemarkItem: FC<ICadRemarkItemProps> = ({
  number,
  remark,
  projectId,
  thread,
  active,
  onActivate,
  onStatusChange,
  onFocus,
  onDelete,
  canRemark = true,
}) => {
  const [confirming, setConfirming] = useState(false);
  const [open, setOpen] = useState(false);
  const resolved = remark.status === 'resolved';
  const row = useRef<HTMLLIElement>(null);

  // Выбранное извне (ссылка из общего списка) должно быть видно в прокрутке панели.
  useEffect(() => {
    if (active) row.current?.scrollIntoView?.({ block: 'nearest' });
  }, [active]);

  return (
    <li
      ref={row}
      data-testid="remark-item"
      data-status={remark.status}
      aria-current={active ? 'true' : undefined}
      className={cx(
        'flex min-w-0 flex-col gap-[var(--s-3)] border-b border-border px-[var(--s-5)] py-[var(--s-4)] last:border-b-0',
        active && 'bg-accent-soft',
      )}
    >
      <div className="flex min-w-0 items-start gap-[var(--s-4)]">
        {/* Номер повторяет плашку на листе: открытое - сплошная, проверенное - пунктир и галочка. */}
        <span
          aria-hidden="true"
          className={cx(
            'tabular grid h-[24px] min-w-[28px] shrink-0 place-items-center rounded-[var(--radius-xs)] px-[var(--s-2)] text-xs font-semibold',
            resolved
              ? 'border-2 border-dashed border-[var(--region-image)] text-[var(--region-image)]'
              : 'bg-[var(--sheet-ink-danger)] text-[var(--region-tag-text)]',
          )}
        >
          {resolved ? `${number} ✓` : number}
        </span>
        <button
          type="button"
          onClick={onActivate}
          className="min-h-[44px] min-w-0 flex-1 text-left [overflow-wrap:anywhere]"
          aria-label={`Замечание ${number}: ${remarkTypeLabel(remark.type)}`}
        >
          <span className="block text-sm font-medium">{remarkTypeLabel(remark.type)}</span>
          {remark.comment && (
            <span className="block text-xs whitespace-pre-wrap text-muted">{remark.comment}</span>
          )}
          {remark.carried && !resolved && (
            <span className="block text-xs text-muted">С прежнего расчёта - сверьте участок</span>
          )}
        </button>
      </div>

      {thread && (
        <div className="flex flex-wrap items-center gap-x-[var(--s-4)] gap-y-[var(--s-2)] text-xs text-muted">
          {remarkState(thread) === 'fixed' && <RemarkStateTag state="fixed" />}
          <span className="min-w-0 [overflow-wrap:anywhere]">
            {thread.assignee?.name ?? 'Без исполнителя'}
          </span>
          <Button
            compact
            aria-expanded={open}
            aria-label={`Ответы к замечанию ${number}: ${thread.comments_count}`}
            onClick={() => setOpen((value) => !value)}
            className="max-md:h-[44px]"
          >
            Ответы: {thread.comments_count}
          </Button>
        </div>
      )}
      {thread && open && <RemarkThread projectId={projectId} item={thread} />}

      <div className="flex flex-wrap items-center gap-[var(--s-3)]">
        {canRemark ? (
          <label className="flex min-h-[44px] cursor-pointer items-center gap-[var(--s-3)] text-xs">
            <input
              type="checkbox"
              checked={resolved}
              onChange={(event) => onStatusChange(event.target.checked ? 'resolved' : 'open')}
              className="size-5 shrink-0"
            />
            {REMARK_STATUS_LABELS[remark.status]}
          </label>
        ) : (
          <span className="text-xs text-muted">{REMARK_STATUS_LABELS[remark.status]}</span>
        )}
        {onFocus && (
          <Button compact onClick={onFocus} className="max-md:h-[44px]">
            К участку
          </Button>
        )}
        {!canRemark ? null : confirming ? (
          <span
            className="flex items-center gap-[var(--s-3)]"
            role="group"
            aria-label="Подтверждение удаления"
          >
            <span className="text-xs">Удалить?</span>
            <Button compact variant="danger" onClick={onDelete} className="max-md:h-[44px]">
              Да, удалить
            </Button>
            <Button compact onClick={() => setConfirming(false)} className="max-md:h-[44px]">
              Нет
            </Button>
          </span>
        ) : (
          <Button
            compact
            variant="danger"
            onClick={() => setConfirming(true)}
            aria-label={`Удалить замечание ${number}`}
            className="max-md:h-[44px]"
          >
            Удалить
          </Button>
        )}
      </div>
    </li>
  );
};
