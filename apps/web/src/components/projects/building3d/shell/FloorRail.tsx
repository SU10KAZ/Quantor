'use client';

import { Fragment, type FC, type ReactNode } from 'react';

import { SheetStatusMark } from '@/components/cad/SheetStatusMark';
import { cx } from '@/components/ui';
import type { SheetState } from '@/lib/cad/sheet-state';
import { sheetStatusOf } from '@/lib/sheet-status';

import { useBuildingChrome } from './building-chrome';

export interface IRailFloor {
  readonly key: string;
  readonly name: string;
  /** «+45,000» или что известно вместо отметки. */
  readonly note: string | null;
  /** Листы этажа не нашлись - `null`, значка нет. */
  readonly state: SheetState | null;
  readonly title?: string;
  /** Пометка рядом с именем: качество совмещения, правка высоты. */
  readonly mark?: ReactNode;
}

export interface IRailGroup {
  readonly key: string;
  /** Имя корпуса; корпус один - `null`. */
  readonly label: string | null;
  readonly floors: readonly IRailFloor[];
}

interface IFloorRailProps {
  readonly groups: readonly IRailGroup[];
  readonly selectedKey: string | null;
  readonly onWhole: () => void;
  readonly onSelect: (key: string) => void;
  readonly onHover?: (key: string | null) => void;
  /** Выбор корпуса вида - под общим выбором модели. */
  readonly picker?: ReactNode;
  readonly footer?: ReactNode;
}

const ROW =
  'flex min-h-[44px] w-full cursor-pointer touch-manipulation items-center gap-[var(--s-3)] px-[var(--s-4)] py-[var(--s-1)] text-left text-sm transition-colors hover:bg-surface-muted focus-visible:-outline-offset-2 motion-reduce:transition-none lg:min-h-[34px]';

/** Этажи сверху вниз: состояние листов, имя, отметка. Выбор и наведение - вместе с моделью. */
export const FloorRail: FC<IFloorRailProps> = ({
  groups,
  selectedKey,
  onWhole,
  onSelect,
  onHover,
  picker,
  footer,
}) => {
  const chrome = useBuildingChrome();
  return (
    <>
      {(chrome.picker || picker) && (
        <div className="flex flex-none flex-col gap-[var(--s-2)] border-b border-border p-[var(--s-3)] empty:hidden">
          {chrome.picker}
          {picker}
        </div>
      )}
      <div className="scroll-area min-h-0 flex-1 overflow-y-auto py-[var(--s-2)] [overscroll-behavior:contain]">
        <button
          type="button"
          data-rail-row=""
          aria-current={selectedKey === null ? 'true' : undefined}
          className={cx(
            ROW,
            'font-medium',
            selectedKey === null && 'bg-accent-soft text-accent hover:bg-accent-soft',
          )}
          onClick={onWhole}
        >
          Всё здание
        </button>
        {groups.map((group) => {
          const list = (
            <ul aria-label={group.label === null ? 'Этажи' : `Этажи: ${group.label}`}>
              {group.floors.map((floor) => {
                const selected = floor.key === selectedKey;
                return (
                  <li key={floor.key}>
                    <button
                      type="button"
                      data-rail-row=""
                      aria-current={selected ? 'true' : undefined}
                      title={floor.title}
                      className={cx(
                        ROW,
                        selected && 'bg-accent-soft font-medium text-accent hover:bg-accent-soft',
                      )}
                      onClick={() => onSelect(floor.key)}
                      onMouseEnter={() => onHover?.(floor.key)}
                      onMouseLeave={() => onHover?.(null)}
                      onFocus={() => onHover?.(floor.key)}
                      onBlur={() => onHover?.(null)}
                    >
                      <span className="grid w-[10px] flex-none place-items-center">
                        {floor.state !== null && (
                          <SheetStatusMark status={sheetStatusOf(floor.state)} named />
                        )}
                      </span>
                      <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                        {floor.name}
                        {floor.mark}
                      </span>
                      {floor.note !== null && (
                        <span className="tabular max-w-[50%] flex-none text-right text-xs font-normal text-muted">
                          {floor.note}
                        </span>
                      )}
                    </button>
                  </li>
                );
              })}
            </ul>
          );
          return group.label === null ? (
            <Fragment key={group.key}>{list}</Fragment>
          ) : (
            <section key={group.key} aria-label={group.label}>
              <h3 className="px-[var(--s-4)] pt-[var(--s-4)] pb-[var(--s-1)] text-xs font-medium text-muted [overflow-wrap:anywhere]">
                {group.label}
              </h3>
              {list}
            </section>
          );
        })}
        {footer}
      </div>
    </>
  );
};
