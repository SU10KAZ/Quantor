import type { FC } from 'react';

import type { CadUndergroundSumRead } from '@quantor/api-client';

import { isAbsent, type Ledger } from './types';
import { formatSum, partsCount } from './underground-texts';

interface ITotalsProps {
  readonly ledger: Pick<Ledger, 'totals' | 'incomplete' | 'parts'>;
}

interface IRowProps {
  readonly title: string;
  readonly value: string;
  readonly note?: string;
}

const Row: FC<IRowProps> = ({ title, value, note }) => (
  <div className="flex min-w-0 items-baseline justify-between gap-[var(--s-3)] text-xs">
    <dt className="min-w-0">
      {title}
      {note !== undefined && <span className="text-muted"> · {note}</span>}
    </dt>
    <dd className="m-0 shrink-0 font-medium">{value}</dd>
  </div>
);

/** Непустые суммы: строка «0 участков» ничего не говорит. */
const rowsOf = (
  rows: readonly (readonly [string, CadUndergroundSumRead | null])[],
): readonly IRowProps[] =>
  rows.flatMap(([title, sum]) =>
    sum !== null && sum.parts > 0
      ? [{ title, value: formatSum(sum, ''), note: partsCount(sum.parts) }]
      : [],
  );

/** Итог объекта: принятое, допущение внутри него и всё, что в итог не вошло. */
export const UndergroundTotals: FC<ITotalsProps> = ({ ledger: { totals, incomplete, parts } }) => {
  const inside = rowsOf([
    ['В том числе допущение', totals.assumption],
    ['В том числе без состава', totals.no_template],
  ]);
  // Где по проекту ничего нет, площади и не ждут: о таких местах - строка предупреждений.
  const real = parts.filter((part) => !isAbsent(part));
  const unmeasured = real.filter(
    (part) => part.area_m2 === null && part.decision !== 'excluded',
  ).length;
  // Площадь есть, но место занято дважды или сменился масштаб: причина - у самого участка.
  const leftOut = real.filter(
    (part) => part.area_m2 !== null && part.decision === 'accepted' && !part.counted,
  ).length;
  const outside = [
    ...rowsOf([['Не проверено', totals.unreviewed]]),
    ...(unmeasured > 0 ? [{ title: 'Не определено', value: partsCount(unmeasured) }] : []),
    ...(leftOut > 0 ? [{ title: 'Принято, но не вошло', value: partsCount(leftOut) }] : []),
    ...rowsOf([['Не считаем', totals.excluded]]),
  ];
  return (
    <section
      aria-label="Итог"
      className="flex min-w-0 flex-col gap-[var(--s-3)] px-[var(--s-5)] py-[var(--s-4)] md:px-[var(--s-6)]"
    >
      <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-[var(--s-4)]">
        <h3 className="text-sm font-semibold">Принято</h3>
        <strong className="text-lg">{formatSum(totals.accepted, 'пока ничего')}</strong>
      </div>
      {inside.length > 0 && (
        <dl aria-label="Из чего состоит итог" className="m-0 flex flex-col gap-[var(--s-2)]">
          {inside.map((row) => (
            <Row key={row.title} {...row} />
          ))}
        </dl>
      )}
      {outside.length > 0 && (
        <dl
          aria-label="В итог не вошло"
          className="m-0 flex flex-col gap-[var(--s-2)] border-t border-border pt-[var(--s-3)]"
        >
          {outside.map((row) => (
            <Row key={row.title} {...row} />
          ))}
        </dl>
      )}
      {incomplete && totals.accepted !== null && (
        <p className="text-xs text-warning">Итог неполный: ниже — что доделать.</p>
      )}
    </section>
  );
};
