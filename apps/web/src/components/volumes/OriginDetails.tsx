'use client';

import type { FC, ReactNode } from 'react';

import { SheetStatusMark } from '@/components/cad/SheetStatusMark';
import { ButtonLink } from '@/components/ui';
import { IconChevronRight } from '@/components/ui/icons';
import { useSheetHref } from '@/components/vor-fill/useSheetHref';
import { quantitiesText, quantityWithUnit } from '@/lib/volumes/format';
import { placeText } from '@/lib/volumes/table-model';

import { entryStatus } from './entry-status';
import type { IOrigin } from './origin';

/** «Откуда 28,7 м³»; величины нет - так и сказано. */
export const originTitle = ({ row, entry }: IOrigin): string =>
  entry.amount.state === 'value'
    ? `Откуда ${quantityWithUnit({ unit: row.unit, value: entry.amount.value })}`
    : 'Количества нет';

export const originSubtitle = ({ row, entry }: IOrigin): string =>
  `${row.title}, ${entry.known ? placeText(entry) : 'этаж не определён'}`;

/** У мокрых помещений неполнота - непроверенные помещения, а не размеры. */
const incompleteText = (groupKey: string): string =>
  groupKey.startsWith('wet|')
    ? 'Неполно: часть помещений листа не проверена'
    : 'Неполно: часть конструкций листа без размеров';

const Fact: FC<{ readonly label: string; readonly children: ReactNode }> = ({
  label,
  children,
}) => (
  <div className="flex items-baseline justify-between gap-[var(--s-5)] border-b border-border py-[var(--s-4)] last:border-b-0">
    <dt className="flex-none text-muted">{label}</dt>
    <dd className="m-0 min-w-0 text-right [overflow-wrap:anywhere]">{children}</dd>
  </div>
);

/**
 * Что об этом числе известно: лист, его состояние, вклад листа. Размеров и формулы в ответе нет -
 * их показывает сам лист, поэтому здесь стоит переход к нему.
 */
export const OriginDetails: FC<{ readonly projectId: string; readonly origin: IOrigin }> = ({
  projectId,
  origin,
}) => {
  const { row, entry } = origin;
  const { source } = entry;
  const href = useSheetHref(projectId, source, row.key);
  const status = entryStatus(entry);
  const floors = source.floors ?? [];
  const incomplete = source.incomplete === true;
  return (
    <div className="flex flex-col gap-[var(--s-6)]">
      <dl className="m-0 rounded-[var(--radius-lg)] border border-border bg-surface px-[var(--s-6)] py-[var(--s-2)] text-md">
        <Fact label="Лист">{source.label}</Fact>
        <Fact label="Состояние">
          <span className="inline-flex items-center gap-[var(--s-3)]">
            <SheetStatusMark status={status} />
            {status.label}
          </span>
        </Fact>
        {entry.quantities.length > 0 && (
          <Fact label={entry.known ? entry.label : 'С листа'}>
            <span className="tabular font-semibold">{quantitiesText(entry.quantities)}</span>
          </Fact>
        )}
        {floors.length > 1 && (
          <>
            <Fact label={`Этажи листа, ${floors.length}`}>
              {floors.map((floor) => floor.label).join(', ')}
            </Fact>
            {source.quantities && source.quantities.length > 0 && (
              <Fact label="Весь лист">
                <span className="tabular">{quantitiesText(source.quantities)}</span>
              </Fact>
            )}
          </>
        )}
      </dl>
      {(incomplete || source.note) && (
        <div className="flex flex-col gap-[var(--s-2)] text-sm text-muted">
          {incomplete && <p className="m-0 text-warning">{incompleteText(row.key)}</p>}
          {source.note && <p className="m-0">{source.note}</p>}
        </div>
      )}
      <ButtonLink href={href} className="min-h-[44px] w-full text-md">
        Открыть на листе
        <IconChevronRight width={16} height={16} />
      </ButtonLink>
    </div>
  );
};
