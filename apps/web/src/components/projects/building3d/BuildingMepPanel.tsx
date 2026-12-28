'use client';

import { useId, useState, type FC } from 'react';

import { cx } from '@/components/ui';
import { groupMepRows, type IMepSystem } from '@/lib/tender/mep-groups';
import { systemColorToken } from '@/lib/tender/systems';

import { ClipsOverflowNote } from './BuildingCalcPanel';
import type { IBuildingCalc, IBuildingCalcRow } from './useBuildingCalc';

interface IBuildingMepPanelProps extends Pick<IBuildingCalc, 'rows' | 'onToggle'> {
  /** Стены этажей показаны; по умолчанию на вкладке скрыты. */
  readonly wallsShown: boolean;
  readonly onWalls: (shown: boolean) => void;
  /** Крепления не построены из-за предела. */
  readonly clipsOverflow?: boolean;
}

interface IGroupCheckProps {
  readonly label: string;
  readonly rows: readonly IBuildingCalcRow[];
  readonly onToggle: IBuildingCalc['onToggle'];
  readonly strong?: boolean;
  readonly color?: string;
}

const ROW = 'flex min-h-[44px] min-w-0 flex-1 items-center gap-[var(--s-3)] text-sm md:min-h-8';

/** Галочка группы расчётов: включена часть - промежуточное состояние, щелчок включает все. */
const GroupCheck: FC<IGroupCheckProps> = ({ label, rows, onToggle, strong = false, color }) => {
  const on = rows.filter((row) => row.selected).length;
  const all = on === rows.length;
  return (
    <label className={cx(ROW, strong && 'font-medium')}>
      <input
        type="checkbox"
        checked={all}
        ref={(node) => {
          if (node !== null) node.indeterminate = on > 0 && !all;
        }}
        onChange={() => rows.forEach((row) => onToggle(row.layer.calc_id, !all))}
        className="size-5 shrink-0 md:size-4"
      />
      {color !== undefined && (
        <span
          aria-hidden="true"
          // Цвет системы - динамическое значение: токен темы.
          style={{ backgroundColor: color }}
          className={cx(
            'size-3 shrink-0 rounded-[var(--radius-xs)] border border-border-strong',
            on === 0 && 'opacity-30',
          )}
        />
      )}
      <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{label}</span>
    </label>
  );
};

const SystemRow: FC<
  { readonly item: IMepSystem<IBuildingCalcRow> } & Pick<IBuildingCalc, 'onToggle'>
> = ({ item, onToggle }) => {
  const [open, setOpen] = useState(false);
  const listId = useId();
  return (
    <li>
      <div className="flex items-center gap-[var(--s-2)]">
        <GroupCheck
          label={item.label}
          rows={item.rows}
          onToggle={onToggle}
          color={`var(${systemColorToken(item.system)})`}
        />
        <button
          type="button"
          aria-expanded={open}
          aria-controls={listId}
          aria-label={`${open ? 'Свернуть' : 'Показать'} расчёты: ${item.label}`}
          onClick={() => setOpen((value) => !value)}
          className="tabular min-h-[44px] min-w-[44px] flex-none cursor-pointer text-right text-xs text-muted hover:text-text md:min-h-8"
        >
          {item.rows.length} {open ? '▴' : '▾'}
        </button>
      </div>
      <ul id={listId} hidden={!open} className="pb-[var(--s-2)] pl-[var(--s-5)]">
        {item.rows.map((row) => (
          <li key={row.layer.calc_id}>
            <label className={ROW}>
              <input
                type="checkbox"
                checked={row.selected}
                onChange={(event) => onToggle(row.layer.calc_id, event.target.checked)}
                className="size-5 shrink-0 md:size-4"
              />
              <span className="min-w-0 flex-1 text-xs [overflow-wrap:anywhere]">
                {row.layer.title}
              </span>
              {row.failed > 0 && (
                <span className="flex-none text-xs text-danger">ошибок {row.failed}</span>
              )}
            </label>
          </li>
        ))}
      </ul>
    </li>
  );
};

/**
 * Панель вкладки «ВИС (ЭОМ СС)»: сети по разделам и системам, под ними - то, что включают по необходимости:
 * остальные системы и стены. Отдельные расчёты системы раскрываются в её строке.
 */
export const BuildingMepPanel: FC<IBuildingMepPanelProps> = ({
  rows,
  onToggle,
  wallsShown,
  onWalls,
  clipsOverflow = false,
}) => {
  // На телефоне панель закрыла бы модель: там она открывается нажатием.
  const [open, setOpen] = useState(
    () => typeof window !== 'undefined' && window.matchMedia('(min-width: 1024px)').matches,
  );
  const bodyId = useId();
  const sections = groupMepRows(rows);
  const selected = rows.filter((row) => row.selected);
  const total = selected.reduce((sum, row) => sum + row.floors, 0);
  const done = selected.reduce((sum, row) => sum + row.loaded + row.failed, 0);
  const failed = selected.reduce((sum, row) => sum + row.failed, 0);

  return (
    <div
      data-testid="building-mep"
      className="absolute top-[var(--s-3)] right-[var(--s-3)] z-10 flex max-h-[calc(100%-24px)] w-[min(300px,calc(100%-24px))] flex-col overflow-hidden rounded-[var(--radius-sm)] border border-border bg-surface/95 text-sm"
    >
      <button
        type="button"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setOpen((value) => !value)}
        className="flex min-h-[44px] flex-none cursor-pointer items-center justify-between gap-[var(--s-3)] px-[var(--s-3)] text-left font-medium md:min-h-9"
      >
        <span>Что показать</span>
        <span role="status" className="tabular text-xs font-normal text-muted">
          {done < total ? `загрузка ${Math.floor((done / total) * 100)} %` : null}
          {done >= total && failed > 0 ? `не загружено: ${failed}` : null}
        </span>
      </button>
      {clipsOverflow && <ClipsOverflowNote />}
      <div
        id={bodyId}
        hidden={!open}
        className="min-h-0 divide-y divide-border overflow-y-auto border-t border-border px-[var(--s-3)] [overscroll-behavior:contain]"
      >
        {sections.map((section) => (
          <section key={section.key} aria-label={section.label} className="py-[var(--s-2)]">
            <GroupCheck
              strong
              label={section.label}
              rows={section.systems.flatMap((item) => item.rows)}
              onToggle={onToggle}
            />
            <ul className="pl-[var(--s-4)]">
              {section.systems.map((item) => (
                <SystemRow key={item.system} item={item} onToggle={onToggle} />
              ))}
            </ul>
          </section>
        ))}
        <section aria-label="Архитектура" className="py-[var(--s-2)]">
          <label className={cx(ROW, 'font-medium')}>
            <input
              type="checkbox"
              checked={wallsShown}
              onChange={(event) => onWalls(event.target.checked)}
              className="size-5 shrink-0 md:size-4"
            />
            <span>Архитектура: стены</span>
          </label>
        </section>
      </div>
    </div>
  );
};
