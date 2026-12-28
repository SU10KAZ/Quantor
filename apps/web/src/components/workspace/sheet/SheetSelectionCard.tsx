'use client';

import type { FC } from 'react';

import { Button, cx } from '@/components/ui';
import { IconRemarks } from '@/components/ui/icons';
import type { IConstructionBrief } from '@/lib/cad/construction-formula';

export interface ICardAction {
  readonly onClick: () => void;
  /** Почему кнопка сейчас не работает; `null` - работает. */
  readonly blocked: string | null;
}

interface ISheetSelectionCardProps {
  readonly brief: IConstructionBrief;
  readonly placement: 'float' | 'below3d' | 'sheet';
  /** Оговорка под числом: «на проверке», «итог по монолиту считаем по КР». */
  readonly notes: readonly string[];
  /** `byKeyboard` - кнопка исчезнет вместе с карточкой, фокус надо вернуть. */
  readonly onClose: (byKeyboard: boolean) => void;
  readonly onFix: (() => void) | null;
  readonly remark: ICardAction | null;
}

const ICON = 'h-4 w-4 flex-none';

const PENCIL = (
  <svg
    aria-hidden="true"
    viewBox="0 0 24 24"
    className={ICON}
    fill="none"
    stroke="currentColor"
    strokeWidth="1.8"
    strokeLinecap="round"
    strokeLinejoin="round"
  >
    <path d="M4 20h4L19 9l-4-4L4 16z" />
  </svg>
);

const CROSS = (
  <svg
    aria-hidden="true"
    viewBox="0 0 24 24"
    className="h-[14px] w-[14px]"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
  >
    <path d="M6 6l12 12M18 6L6 18" />
  </svg>
);

/** Выбранная на плане или в 3D конструкция: объём, из чего он получился и что с ней сделать. */
export const SheetSelectionCard: FC<ISheetSelectionCardProps> = ({
  brief,
  placement,
  notes,
  onClose,
  onFix,
  remark,
}) => {
  const phone = placement === 'sheet';
  const { title, total, missing, formula, facts } = brief;
  const amount = total && (
    <p
      data-testid="selection-total"
      className={cx(
        'tabular m-0 leading-tight font-semibold whitespace-nowrap',
        phone ? 'text-xl' : 'text-2xl',
      )}
    >
      {total.value} {total.unit}
    </p>
  );
  // На телефоне таблица заняла бы полчертежа: множители видны в формуле, без неё - одной строкой.
  const factsLine =
    phone && formula === null
      ? facts.map((fact) => `${fact.label} ${fact.value}`).join(' · ')
      : null;

  return (
    <section
      aria-label={`Выбрано: ${title}`}
      data-testid="sheet-selection"
      className="scroll-area flex min-h-0 flex-col gap-[var(--s-4)] overflow-y-auto overscroll-contain p-[var(--s-3)]"
    >
      <header className="flex min-w-0 items-center gap-[var(--s-4)]">
        <span aria-hidden="true" className="h-3 w-3 flex-none rounded-[3px] bg-[var(--cad-pick)]" />
        <h2 className="m-0 min-w-0 flex-1 text-sm font-semibold [overflow-wrap:anywhere]">
          {title}
        </h2>
        {phone && amount}
        <button
          type="button"
          aria-label="Снять выбор"
          onClick={(event) => onClose(event.detail === 0)}
          className="press -my-[var(--s-2)] -mr-[var(--s-2)] grid h-9 w-9 flex-none touch-manipulation place-items-center rounded-[var(--radius-xs)] text-muted hover:bg-surface-muted hover:text-text focus-visible:-outline-offset-2 max-lg:h-[44px] max-lg:w-[44px]"
        >
          {CROSS}
        </button>
      </header>

      <div
        className={cx(
          'min-w-0 gap-[var(--s-4)]',
          placement === 'below3d'
            ? 'grid grid-cols-[repeat(auto-fit,minmax(min(100%,200px),1fr))] items-center gap-x-[var(--s-6)]'
            : 'flex flex-col',
        )}
      >
        <div className="flex min-w-0 flex-col gap-[var(--s-2)]">
          {!phone && amount}
          {missing !== null && <p className="m-0 text-sm text-warning">{missing}</p>}
          {formula !== null && (
            <p data-testid="selection-formula" className="tabular m-0 text-sm text-muted">
              {formula}
            </p>
          )}
          {factsLine && <p className="m-0 text-sm text-muted">{factsLine}</p>}
          {notes.map((note) => (
            <p key={note} className="m-0 text-xs text-muted">
              {note}
            </p>
          ))}
        </div>
        {!phone && facts.length > 0 && (
          <dl className="m-0 flex min-w-0 flex-col gap-[var(--s-2)] text-sm">
            {facts.map((fact) => (
              <div key={fact.label} className="flex min-w-0 justify-between gap-[var(--s-4)]">
                <dt className="min-w-0 text-muted">
                  {fact.label}
                  {fact.note !== null && <span className="block text-xs">{fact.note}</span>}
                </dt>
                <dd className="tabular m-0 flex-none">{fact.value}</dd>
              </div>
            ))}
          </dl>
        )}
      </div>

      {(onFix !== null || remark !== null) && (
        <div className="flex flex-col gap-[var(--s-2)]">
          <div className="flex min-w-0 gap-[var(--s-3)]">
            {onFix !== null && (
              <Button className="min-w-0 flex-1" icon={PENCIL} onClick={onFix}>
                Исправить
              </Button>
            )}
            {remark !== null && (
              <Button
                className="min-w-0 flex-1"
                icon={<IconRemarks aria-hidden="true" className={ICON} />}
                disabled={remark.blocked !== null}
                onClick={remark.onClick}
              >
                Замечание
              </Button>
            )}
          </div>
          {remark !== null && remark.blocked !== null && (
            <p className="m-0 text-xs text-muted">{remark.blocked}</p>
          )}
        </div>
      )}
    </section>
  );
};
