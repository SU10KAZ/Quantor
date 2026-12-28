'use client';

import type { FC } from 'react';

import { formatNumber } from '@/lib/cad/view-format';
import type { IBuildingCalcItem, IBuildingCalcSelection } from '@/lib/tender/building-calc-layer';
import { ceilingZones, type ICeilingRow } from '@/lib/tender/ceiling';
import { floorNumberOf } from '@/lib/tender/item-floors';
import { systemColorToken } from '@/lib/tender/systems';

interface IBuildingCeilingProps {
  /** Расчёты выбранного этажа. */
  readonly items: readonly IBuildingCalcItem[];
  readonly floorKey: string;
  /** Подпись этажа: по ней отбираются объекты части этажей типового листа. */
  readonly floorLabel: string;
  readonly onSelect: (selection: IBuildingCalcSelection) => void;
  /** Не вся геометрия загружена: итог был бы неполным. */
  readonly pending?: boolean;
}

const mm = (value: number): string => formatNumber(value, 0, 'мм');

const Line: FC<{ row: ICeilingRow }> = ({ row }) => (
  <>
    <span
      aria-hidden="true"
      // Цвет системы - динамическое значение: токен темы.
      style={{ backgroundColor: `var(${systemColorToken(row.system)})` }}
      className="size-3 flex-none rounded-[var(--radius-xs)] border border-border-strong"
    />
    <span className="min-w-0 flex-1 text-left [overflow-wrap:anywhere]">
      {row.title}
      {row.note && <span className="block text-xs text-muted">{row.note}</span>}
    </span>
    <span className="tabular flex-none">{mm(row.takesMm)}</span>
  </>
);

const ROW = 'flex min-h-[44px] w-full items-center gap-[var(--s-3)] text-sm md:min-h-8';

/** Раздел «Потолок» панели этажа: по зонам - что занимают расчёты и где низ потолка. */
export const BuildingCeiling: FC<IBuildingCeilingProps> = ({
  items,
  floorKey,
  floorLabel,
  onSelect,
  pending = false,
}) => {
  const zones = ceilingZones(items, floorNumberOf(floorLabel));
  if (zones.length === 0) return null;
  return (
    <section aria-label="Потолок" className="flex min-w-0 flex-col gap-[var(--s-3)]">
      <h3 className="m-0 text-sm font-medium">Потолок</h3>
      {zones.map((zone) => (
        <div key={zone.zone} className="min-w-0">
          <p className="m-0 text-sm [overflow-wrap:anywhere]">{zone.zone}</p>
          <p className="m-0 text-xs text-muted">Низ плиты: {mm(zone.slabMm)} от пола</p>
          {zone.note && (
            <p className="m-0 text-xs text-muted [overflow-wrap:anywhere]">{zone.note}</p>
          )}
          <ul className="m-0 list-none p-0">
            {zone.rows.map((row, index) => {
              const { object } = row;
              return (
                <li key={`${index}:${row.calcId}`}>
                  {object ? (
                    <button
                      type="button"
                      onClick={() =>
                        onSelect({ floorKey, calcId: row.calcId, ...object, joint: null })
                      }
                      className={`${ROW} press cursor-pointer hover:bg-surface-muted`}
                    >
                      <Line row={row} />
                    </button>
                  ) : (
                    <div className={ROW}>
                      <Line row={row} />
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
          {pending ? (
            <p role="status" className="m-0 text-sm text-muted">
              Итог не показан: загружены не все включённые расчёты этажа
            </p>
          ) : (
            <p className="m-0 text-sm font-medium [overflow-wrap:anywhere]">
              Сети занимают {mm(zone.slabMm - zone.lowMm)} под плитой, подвесной потолок не выше{' '}
              {mm(zone.lowMm)} от пола - по включённым расчётам
            </p>
          )}
        </div>
      ))}
    </section>
  );
};
