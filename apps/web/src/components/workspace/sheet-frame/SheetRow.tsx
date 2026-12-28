'use client';

import type { FC, ReactNode } from 'react';

import { Button, SegmentedControl } from '@/components/ui';
import { IconRemarks } from '@/components/ui/icons';

import type { ISheetHeading } from './sheet-heading';
import { SheetState, SheetTitle } from './SheetTitle';

export interface ISheetRemark {
  /** Идёт отметка участка: та же кнопка её отменяет. */
  readonly marking: boolean;
  /** Почему отметить нельзя; `null` - можно. */
  readonly blocked: string | null;
  readonly onClick: () => void;
}

export interface ISheetViews {
  readonly items: readonly number[];
  readonly value: number;
  readonly onChange: (view: number) => void;
}

interface ISheetRowProps {
  readonly heading: ISheetHeading;
  /** Кнопка списка листов: на планшете он закрыт. */
  readonly list?: ReactNode;
  /** На листе несколько видов; `null` - один. */
  readonly views: ISheetViews | null;
  readonly switcher: ReactNode;
  readonly remark: ISheetRemark | null;
  readonly menu: ReactNode;
  readonly decision: ReactNode;
}

export const REMARK_HINT = 'Обведите место на плане и напишите, что не так';

/** Строка листа: что открыто, как показать, замечание и решение. */
export const SheetRow: FC<ISheetRowProps> = ({
  heading,
  list = null,
  views,
  switcher,
  remark,
  menu,
  decision,
}) => (
  <div
    data-testid="sheet-row"
    className="grid min-h-[52px] min-w-0 flex-none grid-cols-[minmax(0,1fr)_auto] items-center gap-x-[var(--s-5)] gap-y-[var(--s-3)] border-b border-border bg-surface px-[var(--s-5)] py-[var(--s-3)] lg:grid-cols-[minmax(0,1fr)_auto_minmax(max-content,1fr)]"
  >
    <div className="flex min-w-0 items-center gap-[var(--s-5)] max-lg:order-1">
      {list}
      <SheetTitle heading={heading} />
      <SheetState heading={heading} />
      {views && (
        <SegmentedControl
          compact
          label="Вид листа"
          value={views.value}
          options={views.items.map((item) => ({ value: item, label: `Вид ${item}` }))}
          onChange={views.onChange}
          className="max-lg:h-[44px]"
        />
      )}
    </div>
    <div className="flex items-center justify-center max-lg:order-3 max-lg:justify-start max-lg:empty:hidden">
      {switcher}
    </div>
    <div className="flex min-w-0 items-center justify-end gap-[var(--s-4)] max-lg:order-2 max-lg:contents">
      <div className="flex flex-none items-center justify-end gap-[var(--s-4)] max-lg:order-2">
        {menu}
      </div>
      <div className="flex flex-none items-center justify-end gap-[var(--s-4)] max-lg:order-4">
        {remark && (
          <Button
            aria-pressed={remark.marking}
            disabled={remark.blocked !== null}
            title={remark.blocked ?? REMARK_HINT}
            icon={<IconRemarks aria-hidden="true" width={16} height={16} />}
            className="max-lg:h-[44px]"
            onClick={remark.onClick}
          >
            {remark.marking ? 'Отменить отметку' : 'Замечание'}
          </Button>
        )}
        {decision}
      </div>
    </div>
  </div>
);
