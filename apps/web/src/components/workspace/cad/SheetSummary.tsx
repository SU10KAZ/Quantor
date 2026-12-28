'use client';

import type { CadConstructionsRead } from '@quantor/api-client';
import type { FC } from 'react';

import { sheetAttention, sheetSums } from '@/lib/cad/sheet-summary';
import { formatNumber } from '@/lib/cad/view-format';

interface ISheetSummaryProps {
  readonly data: CadConstructionsRead;
  readonly activeGroup: string | null;
  readonly onSelectGroup: (key: string, ids: readonly string[]) => void;
}

/**
 * Итог листа, пока ничего не выбрано: посчитанные объёмы и то, что требует внимания. Строка
 * внимания подсвечивает свои конструкции на плане и в 3D. Подробный свод - в «Конструкциях».
 */
export const SheetSummary: FC<ISheetSummaryProps> = ({ data, activeGroup, onSelectGroup }) => {
  const sums = sheetSums(data);
  const attention = sheetAttention(data);
  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-6)]">
      <section aria-label="Итог листа" className="flex min-w-0 flex-col gap-[var(--s-3)]">
        <h3 className="text-md font-semibold">Итог листа</h3>
        {sums.length === 0 ? (
          <p className="text-sm text-muted">Посчитанных конструкций на листе нет.</p>
        ) : (
          <dl className="m-0 flex flex-col text-sm">
            {sums.map((sum) => (
              <div
                key={sum.label}
                className="flex min-h-[36px] items-center justify-between gap-[var(--s-4)] border-t border-border first:border-t-0"
              >
                <dt className="min-w-0">{sum.label}</dt>
                <dd className="tabular m-0 flex-none font-semibold">
                  {formatNumber(sum.value, sum.digits)} {sum.unit}
                </dd>
              </div>
            ))}
          </dl>
        )}
      </section>

      <section aria-label="Требует внимания" className="flex min-w-0 flex-col gap-[var(--s-3)]">
        <h3 className="text-md font-semibold">Требует внимания</h3>
        {attention.length === 0 ? (
          <p className="text-sm text-muted">По конструкциям вопросов нет.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-[var(--s-2)] p-0 text-sm">
            {attention.map((row) => (
              <li key={row.key}>
                {row.ids.length > 0 ? (
                  <button
                    type="button"
                    aria-pressed={activeGroup === row.key}
                    onClick={() => onSelectGroup(row.key, row.ids)}
                    className="flex min-h-[44px] w-full items-center justify-between gap-[var(--s-4)] rounded-[var(--radius-sm)] border border-border px-[var(--s-4)] text-left transition-colors hover:bg-surface-muted aria-pressed:border-accent aria-pressed:bg-accent-soft"
                  >
                    {row.label}
                    <span className="tabular flex-none text-muted">{row.count}</span>
                  </button>
                ) : (
                  <p className="flex min-h-[36px] items-center justify-between gap-[var(--s-4)] px-[var(--s-4)]">
                    {row.label}
                    <span className="tabular flex-none text-muted">{row.count}</span>
                  </p>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <p className="text-xs text-muted">
        Нажмите на стену на плане или в 3D, чтобы увидеть её объём.
      </p>
    </div>
  );
};
