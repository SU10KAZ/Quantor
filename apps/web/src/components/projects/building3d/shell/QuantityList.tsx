import type { FC } from 'react';

import { MASK_BEAM_COLOR, REVIEW_TONE, siteTokens } from '@/lib/cad/building-viewer-colors';
import type { IQuantityRow } from '@/lib/cad/floor-quantities';
import type { SheetState } from '@/lib/cad/sheet-state';
import { formatNumber } from '@/lib/cad/view-format';

interface IQuantityListProps {
  readonly review?: boolean;
  readonly rows: readonly IQuantityRow[];
  /** Состояние листа этих количеств; `null` - неизвестно, поэтому и не названо. */
  readonly state: SheetState | null;
}

const titleOf = (state: SheetState | null): string => {
  if (state === null) return 'Количества';
  return state === 'done' ? 'Принято' : 'На проверке';
};

/** Количества одного листа под словом «Принято» или «На проверке»: числа сервера без сложения. */
export const QuantityList: FC<IQuantityListProps> = ({ rows, state, review }) => (
  <section aria-label={titleOf(state)}>
    <h3 className="text-xs font-medium text-muted">{titleOf(state)}</h3>
    <dl className="mt-[var(--s-1)] divide-y divide-border">
      {rows.map(({ key, label, value, unit, token }) => (
        <div key={key} className="flex items-center gap-[var(--s-3)] py-[var(--s-3)] text-md">
          <dt className="flex min-w-0 flex-1 items-center gap-[var(--s-3)] [overflow-wrap:anywhere]">
            <span
              aria-hidden="true"
              // Цвет материала тот же, что на модели, - динамическое значение.
              style={
                review
                  ? { backgroundColor: `var(${siteTokens[REVIEW_TONE]})` }
                  : key === 'beams'
                    ? { backgroundColor: MASK_BEAM_COLOR }
                    : token === null
                      ? undefined
                      : { backgroundColor: `var(${token})` }
              }
              className="size-3 flex-none rounded-[var(--radius-xs)]"
            />
            {label}
          </dt>
          <dd className="tabular flex-none text-right">
            {value === null ? (
              <span className="text-xs text-muted">не определено</span>
            ) : (
              formatNumber(value, 1, unit)
            )}
          </dd>
        </div>
      ))}
    </dl>
  </section>
);
