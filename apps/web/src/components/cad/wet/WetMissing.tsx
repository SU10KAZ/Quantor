'use client';

import type { FC } from 'react';

import type { CadWetExplRead } from '@quantor/api-client';

import { Button } from '@/components/ui';

import type { IWetActions, IWetManual } from './types';
import { explText, formatArea, isWetClass, roomLabel } from './wet-texts';

interface IWetMissingProps {
  /** Помещения экспликации, которых на плане не нашли. */
  items: readonly CadWetExplRead[];
  actions: IWetActions;
  manual: IWetManual;
  /** Обвести сейчас нельзя: идёт запись, другая обводка или экран узкий. */
  cannotDraw: boolean;
}

const ACTION = 'max-md:h-[44px]';

/**
 * Есть в экспликации, нет на плане: место неизвестно, показать на чертеже нечего. Площадь
 * экспликации - подсказка, в итог она не идёт.
 */
export const WetMissing: FC<IWetMissingProps> = ({ items, actions, manual, cannotDraw }) => (
  <div className="flex min-w-0 flex-col gap-[var(--s-2)]">
    <h4 className="text-xs font-semibold">В экспликации есть, на плане не найдено</h4>
    <ul
      aria-label="В экспликации есть, на плане не найдено"
      className="m-0 flex list-none flex-col gap-[var(--s-3)] p-0"
    >
      {items.map((item) => {
        const label = roomLabel(item);
        return (
          <li
            key={item.id}
            aria-label={label}
            className="flex min-w-0 flex-col gap-[var(--s-2)] rounded-[var(--radius-sm)] border border-border p-[var(--s-3)]"
          >
            <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-[var(--s-3)] gap-y-[var(--s-1)]">
              <span className="min-w-0 text-sm font-medium [overflow-wrap:anywhere]">{label}</span>
              {item.expl_area_m2 !== null && (
                <span className="text-xs whitespace-nowrap">
                  по экспликации {formatArea(item.expl_area_m2)}
                </span>
              )}
            </div>
            <p className="text-xs text-warning">{explText(item)}</p>
            {actions.canWrite && (
              <div className="flex flex-wrap gap-[var(--s-2)]">
                <Button
                  compact
                  aria-label={`Обвести на плане: ${label}`}
                  className={ACTION}
                  disabled={cannotDraw}
                  onClick={() =>
                    manual.onStart({
                      mark: item.mark,
                      name: item.name,
                      // Кухня вне счёта: обводят её зону у мойки и плиты.
                      roomClass: item.whole_kitchen
                        ? 'kitchen'
                        : isWetClass(item.room_class)
                          ? item.room_class
                          : null,
                      owner: item.owner,
                      markId: null,
                      kitchenOnly: item.whole_kitchen,
                      replaces: null,
                    })
                  }
                >
                  Обвести на плане
                </Button>
                <Button
                  compact
                  variant="ghost"
                  aria-label={`Не считать: ${label}`}
                  className={ACTION}
                  disabled={actions.pending || !actions.canDecide}
                  onClick={() => actions.onExclude(item.id)}
                >
                  Не считать
                </Button>
              </div>
            )}
          </li>
        );
      })}
    </ul>
  </div>
);
