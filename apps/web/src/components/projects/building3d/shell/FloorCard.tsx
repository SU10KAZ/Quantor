import type { FC, ReactNode } from 'react';

import { SheetStatusBadge } from '@/components/cad/SheetStatusBadge';
import { Button } from '@/components/ui';
import type { SheetState } from '@/lib/cad/sheet-state';
import { sheetStatusOf } from '@/lib/sheet-status';

import { Disclosure } from './Disclosure';

interface IFloorCardProps {
  readonly title: string;
  readonly place?: string | null;
  readonly state: SheetState | null;
  /** «+45,000»; не определена - `null`. */
  readonly elevation: string | null;
  /** Количества и пояснения к ним. */
  readonly children?: ReactNode;
  readonly onOpenPlan: () => void;
  /** Второстепенное действие рядом с главной кнопкой. */
  readonly secondary?: ReactNode;
  readonly details?: ReactNode;
}

/** Карточка выбранного этажа: состояние, отметка, количества и одна главная кнопка. */
export const FloorCard: FC<IFloorCardProps> = ({
  title,
  place,
  state,
  elevation,
  children,
  onOpenPlan,
  secondary,
  details,
}) => (
  <section aria-label="Этаж" className="flex min-w-0 flex-col gap-[var(--s-5)] p-[var(--s-5)]">
    <div>
      <div className="flex flex-wrap items-center justify-between gap-x-[var(--s-4)] gap-y-[var(--s-2)]">
        <h2 className="min-w-0 text-xl font-semibold [overflow-wrap:anywhere]">{title}</h2>
        {state !== null && <SheetStatusBadge status={sheetStatusOf(state)} />}
      </div>
      {place && <p className="text-xs text-muted [overflow-wrap:anywhere]">{place}</p>}
      <p className="tabular mt-[var(--s-1)] text-sm text-muted">
        {elevation === null ? 'Отметка не определена' : `Отметка ${elevation}`}
      </p>
    </div>
    {children}
    <div className="flex flex-col gap-[var(--s-2)]">
      <Button variant="primary" className="w-full justify-center" onClick={onOpenPlan}>
        Открыть план этажа
      </Button>
      {secondary}
    </div>
    {details && <Disclosure title="Подробнее">{details}</Disclosure>}
  </section>
);
