'use client';

import { useId, type FC, type ReactElement, type ReactNode } from 'react';

import { Button, cx } from '@/components/ui';

import { isAbsent, type IPartActions, type Ledger, type Part, type PartKind } from './types';
import { canAccept } from './underground-codes';
import { KIND_LABELS, formatSum, partsCount, type ISection } from './underground-texts';
import { UndergroundPartCard } from './UndergroundPartCard';

interface ISectionProps {
  readonly projectId: string;
  readonly section: ISection;
  readonly ledger: Ledger;
  readonly open: boolean;
  readonly activeId: string | null;
  readonly actions: IPartActions;
  readonly hasTemplates: boolean;
  /** Телефон: провести новое на листе нельзя, скосы ввести можно. */
  readonly compact: boolean;
  /** Открытая форма: место участка `partId` или конец списка раздела у нового. */
  readonly form: {
    readonly kind: PartKind;
    readonly partId: string | null;
    readonly node: ReactNode;
  } | null;
  readonly onToggle: () => void;
  readonly onShow: (part: Part) => void;
}

/** Раздел: участки своих видов, итог и массовое принятие. */
export const UndergroundSection: FC<ISectionProps> = ({
  projectId,
  section,
  ledger,
  open,
  activeId,
  actions,
  hasTemplates,
  compact,
  form,
  onToggle,
  onShow,
}) => {
  const absentId = useId();
  const parts = ledger.parts.filter((part) => section.kinds.includes(part.kind));
  const fresh = parts.filter((part) => part.decision === null);
  const ready = fresh.filter(canAccept);
  const absent = ready.filter(isAbsent).length;
  const mine = form !== null && section.kinds.includes(form.kind) ? form : null;
  const sums = section.kinds.flatMap((kind) => {
    const total = ledger.totals.by_kind.find((item) => item.kind === kind)?.accepted ?? null;
    if (total === null) return [];
    const area = formatSum(total, '');
    return [section.kinds.length > 1 ? `${KIND_LABELS[kind].toLowerCase()} ${area}` : area];
  });
  // Место формы - строка списка с постоянным ключом: участок могли удалить, пока его правят, а
  // в другом месте дерева форма началась бы заново.
  const formRow = mine !== null && (
    <li key="form" className="min-w-0">
      {mine.node}
    </li>
  );
  const rows: ReactElement[] = parts.map((part) =>
    formRow && mine?.partId === part.id ? (
      formRow
    ) : (
      <UndergroundPartCard
        key={part.id}
        projectId={projectId}
        part={part}
        parts={ledger.parts}
        active={part.id === activeId}
        actions={actions}
        hasTemplates={hasTemplates}
        onShow={onShow}
      />
    ),
  );
  // Новый участок или тот, что удалили.
  if (formRow && !parts.some((part) => part.id === mine?.partId)) rows.push(formRow);
  const drawable = !compact || section.kinds.includes('slope');
  return (
    <section
      id={`underground-${section.key}`}
      aria-label={section.title}
      className="flex min-w-0 scroll-mt-[var(--s-5)] flex-col gap-[var(--s-3)] border-t border-border px-[var(--s-5)] py-[var(--s-3)] md:px-[var(--s-6)]"
    >
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        className="flex min-h-[44px] w-full min-w-0 items-center justify-between gap-[var(--s-3)] text-left"
      >
        <span className="flex min-w-0 flex-col">
          <span className="text-sm font-semibold">{section.title}</span>
          <span className="text-xs text-muted">
            {parts.length === 0
              ? 'пока пусто'
              : [
                  partsCount(parts.length),
                  ...(fresh.length > 0 ? [`не проверено ${fresh.length}`] : []),
                  ...(sums.length > 0 ? [`принято: ${sums.join(', ')}`] : []),
                ].join(' · ')}
          </span>
          {!open && mine !== null && (
            <span className="text-xs text-warning">незаконченная правка</span>
          )}
        </span>
        <span aria-hidden="true" className="shrink-0 text-muted">
          {open ? '−' : '+'}
        </span>
      </button>
      {/* Раздел с открытой формой прячется, а не убирается: набранное пропало бы вместе с ней. */}
      {(open || mine !== null) && (
        <div
          className={cx(
            'flex min-w-0 flex-col gap-[var(--s-3)] pb-[var(--s-3)]',
            !open && 'hidden',
          )}
        >
          <p className="text-xs text-muted">{section.hint}</p>
          {actions.canWrite && ready.length > 1 && (
            <div className="flex min-w-0 flex-wrap items-center gap-x-[var(--s-3)] gap-y-[var(--s-1)]">
              <Button
                className="max-md:h-[44px]"
                aria-describedby={absent > 0 ? absentId : undefined}
                disabled={actions.pending || actions.locked}
                onClick={() =>
                  actions.onDecide(
                    ready.map((part) => part.id),
                    'accepted',
                  )
                }
              >
                Принять все: {ready.length}
              </Button>
              {absent > 0 && (
                <span id={absentId} className="text-xs text-muted">
                  из них «по проекту нет»: {absent}
                </span>
              )}
            </div>
          )}
          {rows.length > 0 && (
            <ul className="m-0 flex list-none flex-col gap-[var(--s-3)] p-0">{rows}</ul>
          )}
          {actions.canWrite && mine === null && drawable && (
            <div className="flex flex-wrap gap-[var(--s-2)]">
              {section.kinds.map((kind) => (
                <Button
                  key={kind}
                  className="max-md:h-[44px]"
                  disabled={actions.pending || actions.locked}
                  onClick={() => actions.onAdd(kind)}
                >
                  Добавить: {KIND_LABELS[kind].toLowerCase()}
                </Button>
              ))}
            </div>
          )}
          {actions.canWrite && !drawable && (
            <p className="text-xs text-muted">Новый участок обводят на компьютере.</p>
          )}
        </div>
      )}
    </section>
  );
};
