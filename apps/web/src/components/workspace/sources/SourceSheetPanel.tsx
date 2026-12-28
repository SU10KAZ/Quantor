'use client';

import type {
  TenderQuantityRowRead,
  TenderSourceCalcRead,
  TenderSourceSheetDetailRead,
  TenderSourceViewRead,
} from '@quantor/api-client';
import Link from 'next/link';
import { useEffect, useRef, useState, type FC } from 'react';

import { SystemSwatch } from '@/components/tender/SystemSwatch';
import { ErrorState, SkeletonRows, cx } from '@/components/ui';
import { errorMessage, extractCode, extractMessage } from '@/lib/errors';
import { layerTitle } from '@/lib/tender/geometry';
import { isElectrical } from '@/lib/tender/mep-groups';
import { BASIS_LABELS, formatQty } from '@/lib/tender/present';
import { sourceMarkId } from '@/lib/tender/source-marks';

import type { ISourcePanel } from './useWorkspaceSources';

/**
 * Правая панель «Данные с листа»: что каждый действующий расчёт взял с открытого листа - строки
 * ведомости и отметки на чертеже.
 */

/** Сколько расчётов на листе ещё показываются раскрытыми. */
export const OPEN_CALCS_LIMIT = 3;
/** Сколько строк отметок видно до «Показать все». */
export const MARKS_LIMIT = 30;

const KIND_LABELS: Readonly<Record<TenderSourceSheetDetailRead['kind'], string>> = {
  plan: 'План',
  scheme: 'Схема',
  text: 'Текст',
};

const CHECKBOX = 'h-[16px] w-[16px] flex-none accent-[var(--accent)]';
const TOUCH = 'min-h-[44px] md:min-h-[32px]';

const Row: FC<{ readonly row: TenderQuantityRowRead }> = ({ row }) => {
  const [open, setOpen] = useState(false);
  return (
    <>
      <tr className="border-t border-border align-top">
        <td className="py-[var(--s-1)] pr-[var(--s-3)] [overflow-wrap:anywhere]">
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen((value) => !value)}
            className={cx('press w-full text-left hover:underline', TOUCH)}
          >
            {row.name}
          </button>
        </td>
        <td className="tabular py-[var(--s-3)] text-right whitespace-nowrap">
          {formatQty(row.qty)} {row.unit}
        </td>
      </tr>
      {open && (
        <tr>
          <td colSpan={2} className="pb-[var(--s-3)] text-muted [overflow-wrap:anywhere]">
            Основание: {BASIS_LABELS[row.basis] ?? row.basis}
            {row.note ? ` · ${row.note}` : ''}
          </td>
        </tr>
      )}
    </>
  );
};

interface IMarkGroup {
  readonly text: string;
  readonly ids: readonly string[];
}

/** Отметки расчёта с одинаковым текстом - одной строкой, в порядке первого появления. */
const markGroups = (calc: TenderSourceCalcRead): readonly IMarkGroup[] => {
  const groups = new Map<string, string[]>();
  calc.marks.forEach((mark, index) => {
    const text = mark.text.trim() || 'Без подписи';
    const ids = groups.get(text);
    if (ids) ids.push(sourceMarkId(calc.version_id, index));
    else groups.set(text, [sourceMarkId(calc.version_id, index)]);
  });
  return [...groups].map(([text, ids]) => ({ text, ids }));
};

interface ICalcSectionProps {
  readonly projectId: string;
  readonly calc: TenderSourceCalcRead;
  readonly panel: ISourcePanel;
  /** Расчётов на листе много: раздел свёрнут, в шапке - сколько в нём строк и мест. */
  readonly many: boolean;
}

const CalcSection: FC<ICalcSectionProps> = ({ projectId, calc, panel, many }) => {
  const [open, setOpen] = useState(!many);
  const [all, setAll] = useState(false);
  const [seen, setSeen] = useState<string | null>(null);
  const groups = markGroups(calc);
  const selectedIndex = groups.findIndex(
    (group) => panel.selectedMarkId !== null && group.ids.includes(panel.selectedMarkId),
  );
  const selected = selectedIndex < 0 ? null : panel.selectedMarkId;
  // Выбор на чертеже раскрывает расчёт и, если отметка дальше предела, весь список.
  if (selected !== seen) {
    setSeen(selected);
    if (selected !== null) {
      setOpen(true);
      if (selectedIndex >= MARKS_LIMIT) setAll(true);
    }
  }
  const current = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (selected !== null) current.current?.scrollIntoView({ block: 'nearest' });
  }, [selected]);

  const drawable = calc.marks.length + calc.polylines.length + calc.elements.length > 0;
  const shown = all ? groups : groups.slice(0, MARKS_LIMIT);
  const title = layerTitle(calc);

  return (
    <section aria-label={title} className="flex flex-col gap-[var(--s-3)] border-t border-border">
      <div className="flex items-center gap-[var(--s-3)]">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((value) => !value)}
          className={cx('press flex min-w-0 flex-1 items-center gap-[var(--s-3)] text-left', TOUCH)}
        >
          <span aria-hidden="true" className="w-[10px] flex-none text-muted">
            {open ? '▾' : '▸'}
          </span>
          <SystemSwatch system={calc.system} />
          <span className="min-w-0 text-xs font-medium [overflow-wrap:anywhere]">
            {title}
            {many && (
              <span className="tabular-nums block text-micro font-normal text-muted">
                строк: {calc.rows.length} · мест: {calc.marks.length}
              </span>
            )}
          </span>
        </button>
        {drawable && (
          <label className="grid min-h-[44px] min-w-[44px] flex-none cursor-pointer place-items-center md:min-h-[32px] md:min-w-[32px]">
            <input
              type="checkbox"
              aria-label={`Показывать на листе: ${title}`}
              checked={!panel.hiddenCalcs.has(calc.calc_id)}
              onChange={(event) => panel.onCalcVisible(calc.calc_id, event.target.checked)}
              className={CHECKBOX}
            />
          </label>
        )}
      </div>
      {open && (
        <div className="flex flex-col gap-[var(--s-3)] text-xs">
          {calc.rows.length > 0 && (
            <table aria-label={`Взято в ведомость: ${title}`} className="w-full border-collapse">
              <thead className="sr-only">
                <tr>
                  <th scope="col">Наименование</th>
                  <th scope="col">Количество</th>
                </tr>
              </thead>
              <tbody>
                {calc.rows.map((row) => (
                  <Row key={row.code} row={row} />
                ))}
              </tbody>
            </table>
          )}
          {groups.length > 0 && (
            <>
              <h4 className="m-0 text-micro font-semibold tracking-[0.06em] text-muted uppercase">
                Места на листе: {calc.marks.length}
              </h4>
              <ul aria-label={`Отметки: ${title}`} className="m-0 flex list-none flex-col p-0">
                {shown.map((group) => {
                  const at = selected === null ? -1 : group.ids.indexOf(selected);
                  const active = at >= 0;
                  const total = group.ids.length;
                  return (
                    <li key={group.ids[0]}>
                      <button
                        ref={active ? current : undefined}
                        type="button"
                        aria-current={active ? 'true' : undefined}
                        // Повторное нажатие - следующее место с тем же текстом, по кругу.
                        onClick={() => {
                          const next = group.ids[(at + 1) % total];
                          if (next !== undefined) panel.onSelectMark(next);
                        }}
                        className={cx(
                          'press flex w-full items-center gap-[var(--s-3)] rounded-[var(--radius-xs)] px-[var(--s-3)] text-left',
                          TOUCH,
                          active ? 'bg-accent-soft text-text' : 'text-muted hover:bg-surface-muted',
                        )}
                      >
                        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                          {group.text}
                        </span>
                        {total > 1 && (
                          <span className="tabular-nums flex-none text-muted">
                            {active ? `${at + 1} из ${total}` : `×${total}`}
                          </span>
                        )}
                      </button>
                    </li>
                  );
                })}
              </ul>
            </>
          )}
          {shown.length < groups.length && (
            <button
              type="button"
              onClick={() => setAll(true)}
              className={cx('press self-start text-accent hover:underline', TOUCH)}
            >
              Показать все {groups.length}
            </button>
          )}
          <Link
            href={`/projects/${projectId}/calcs?${new URLSearchParams({
              calc: calc.calc_id,
              version: calc.version_id,
            }).toString()}`}
            className={cx('flex items-center self-start text-accent hover:underline', TOUCH)}
          >
            Открыть расчёт
          </Link>
        </div>
      )}
    </section>
  );
};

/** Сколько ссылок «в 3D» видно до «ещё N». */
export const VIEW_LINKS_LIMIT = 4;

interface IViewLinksProps {
  readonly projectId: string;
  readonly views: readonly TenderSourceViewRead[];
  /** Лист ЭОМ или СС: здание открывается на вкладке «ВИС», а не на конструкциях. */
  readonly electrical: boolean;
}

const ViewLinks: FC<IViewLinksProps> = ({ projectId, views, electrical }) => {
  const [all, setAll] = useState(false);
  // Один вид бывает на листе дважды (план и фрагмент): ссылка вела бы в одно место.
  const unique = views.filter(
    (view, index) => views.findIndex((other) => other.view_key === view.view_key) === index,
  );
  if (unique.length === 0) return null;
  const shown = all ? unique : unique.slice(0, VIEW_LINKS_LIMIT);
  return (
    <div className="flex flex-col items-start gap-[var(--s-2)]">
      {shown.map((view) => (
        <Link
          key={view.view_key}
          href={`/projects/${projectId}/building3d?${new URLSearchParams({
            ...(electrical ? { source: 'mep' } : {}),
            view_key: view.view_key,
          }).toString()}`}
          className={cx(
            'press flex max-w-full items-center rounded-[var(--radius-sm)] border border-border px-[var(--s-4)] text-xs text-accent [overflow-wrap:anywhere] hover:bg-surface-muted',
            TOUCH,
          )}
        >
          {unique.length === 1 ? 'Открыть этаж в 3D' : `${view.label} — 3D`}
        </Link>
      ))}
      {shown.length < unique.length && (
        <button
          type="button"
          onClick={() => setAll(true)}
          className={cx('press text-xs text-accent hover:underline', TOUCH)}
        >
          ещё {unique.length - shown.length}
        </button>
      )}
    </div>
  );
};

interface ISourceSheetPanelProps {
  readonly projectId: string;
  readonly panel: ISourcePanel;
  /** Виды планов листа; нет - ссылок на 3D нет. */
  readonly views?: readonly TenderSourceViewRead[];
}

export const SourceSheetPanel: FC<ISourceSheetPanelProps> = ({ projectId, panel, views = [] }) => {
  const { detail } = panel;
  if (panel.isError) {
    return (
      <ErrorState
        title="Данные листа не загрузились"
        code={extractCode(panel.error)}
        description={extractMessage(panel.error) ?? errorMessage(extractCode(panel.error))}
        onRetry={panel.onRetry}
      />
    );
  }
  if (detail === null) return panel.isPending ? <SkeletonRows rows={6} /> : null;

  const places = [...new Set(detail.calcs.flatMap((calc) => calc.places.map((p) => p.label)))];

  return (
    <div
      key={`${detail.revision_id}:${detail.page_index}`}
      className="flex flex-col gap-[var(--s-4)]"
    >
      <header className="flex flex-col gap-[var(--s-2)]">
        <h3 className="m-0 text-sm font-medium [overflow-wrap:anywhere]">{detail.title}</h3>
        <p className="m-0 text-xs text-muted">{KIND_LABELS[detail.kind]}</p>
        {places.length > 0 && (
          <ul aria-label="Планы на листе" className="m-0 list-none p-0 text-xs">
            {places.map((place) => (
              <li key={place}>{place}</li>
            ))}
          </ul>
        )}
        <ViewLinks
          projectId={projectId}
          views={views}
          electrical={detail.calcs.some(isElectrical)}
        />
        <label className={cx('flex cursor-pointer items-center gap-[var(--s-3)] text-xs', TOUCH)}>
          <input
            type="checkbox"
            checked={panel.overlayOn}
            onChange={(event) => panel.onOverlayChange(event.target.checked)}
            className={CHECKBOX}
          />
          Отметки листа
        </label>
      </header>
      {detail.calcs.map((calc) => (
        <CalcSection
          key={calc.version_id}
          projectId={projectId}
          calc={calc}
          panel={panel}
          many={detail.calcs.length > OPEN_CALCS_LIMIT}
        />
      ))}
    </div>
  );
};
