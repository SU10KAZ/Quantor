'use client';

import type { FC } from 'react';

import type { CadWetSheetRead, CadWetSumRead } from '@quantor/api-client';

import { BASES, BASIS_LABELS, NOT_DEFINED, formatArea, formatSum, roomsCount } from './wet-texts';

interface IWetTotalsProps {
  sheet: Pick<CadWetSheetRead, 'totals' | 'incomplete'>;
}

interface IRowProps {
  title: string;
  sum: CadWetSumRead;
}

/** Вошедшее в итог - целиком; у остального завод ещё не известен, и показан только пол. */
const SumRow: FC<IRowProps & { floorOnly?: boolean }> = ({ title, sum, floorOnly = false }) => (
  <div className="flex min-w-0 flex-col gap-[2px]">
    <div className="flex min-w-0 items-baseline justify-between gap-[var(--s-3)]">
      <dt className="min-w-0">{title}</dt>
      <dd className="m-0 shrink-0 font-medium">
        {floorOnly ? `пол ${formatArea(sum.floor_m2)}` : formatArea(sum.total_m2)}
      </dd>
    </div>
    <dd className="m-0 text-micro text-muted">
      {floorOnly ? roomsCount(sum.rooms) : formatSum(sum)}
    </dd>
  </div>
);

/** Непустые суммы: строка «0 помещений» читателю ничего не говорит. */
const filled = (rows: readonly (readonly [string, CadWetSumRead | null])[]): IRowProps[] =>
  rows.flatMap(([title, sum]) => (sum !== null && sum.rooms > 0 ? [{ title, sum }] : []));

/** Итог листа: принятое с разбивкой по основанию и всё, что в него не вошло. */
export const WetTotals: FC<IWetTotalsProps> = ({ sheet: { totals, incomplete } }) => {
  const { accepted } = totals;
  const parts = filled(BASES.map((basis) => [BASIS_LABELS[basis], totals[basis]]));
  const outside = filled([
    ['Не проверено', totals.unreviewed],
    ['Принято без состава', totals.no_template],
    ['Спорные помещения', totals.disputed],
    ['Вид не определён', totals.unknown],
    ['Исключено', totals.excluded],
  ]);
  const empty = accepted !== null && accepted.rooms === 0;

  return (
    <section aria-label="Итог листа" className="flex min-w-0 flex-col gap-[var(--s-4)] text-xs">
      <div className="flex min-w-0 flex-col gap-[var(--s-1)]">
        <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-[var(--s-3)]">
          <h3 className="text-sm font-semibold">Гидроизоляция этажа</h3>
          <strong className="text-sm">
            {accepted === null
              ? NOT_DEFINED
              : empty
                ? 'ничего не принято'
                : formatArea(accepted.total_m2)}
          </strong>
        </div>
        {accepted !== null && !empty && <p className="text-muted">{formatSum(accepted)}</p>}
        {accepted !== null && incomplete && (
          <p className="text-warning">Итог неполный: ниже есть что доделать.</p>
        )}
      </div>

      {parts.length > 0 && (
        <dl aria-label="Из чего состоит итог" className="m-0 flex flex-col gap-[var(--s-3)]">
          {parts.map((row) => (
            <SumRow key={row.title} {...row} />
          ))}
        </dl>
      )}

      {outside.length > 0 && (
        <div className="flex min-w-0 flex-col gap-[var(--s-3)] border-t border-border pt-[var(--s-4)]">
          <h4 className="font-semibold">В итог не вошло</h4>
          <dl aria-label="В итог не вошло" className="m-0 flex flex-col gap-[var(--s-3)]">
            {outside.map((row) => (
              <SumRow key={row.title} {...row} floorOnly />
            ))}
          </dl>
        </div>
      )}
    </section>
  );
};
