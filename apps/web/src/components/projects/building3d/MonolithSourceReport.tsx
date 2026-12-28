'use client';

import type { CadMonolithSourceFloorRead, CadMonolithSourceSheetRead } from '@quantor/api-client';
import { useMemo, useState } from 'react';

import {
  EmptyState,
  ErrorState,
  SegmentedControl,
  SkeletonRows,
  StatusBadge,
  type BadgeTone,
} from '@/components/ui';
import {
  OUTCOME_LABEL,
  floorSections,
  formatArea,
  formatMark,
  sheetName,
  unknownReasons,
  useMonolithSource,
  type MonolithOutcome,
  type OutcomeFilter,
} from '@/lib/cad/monolith-source';
import { extractCode } from '@/lib/errors';

import { MonolithSourceStatus } from './MonolithSourceStatus';

interface IMonolithSourceReportProps {
  projectId: string;
  /** Страница PDF - с единицы. */
  onOpen: (revision: string, page: number) => void;
}

const TONE: Record<MonolithOutcome, BadgeTone> = {
  matched: 'success',
  diverged: 'danger',
  unknown: 'neutral',
};
const LINK =
  'flex min-h-[44px] cursor-pointer items-center text-left text-accent underline-offset-4 hover:underline [overflow-wrap:anywhere]';
const SUMMARY = 'min-h-[44px] cursor-pointer py-3 [touch-action:manipulation]';
// На телефоне строка таблицы - карточка: пять колонок в 360 px не помещаются.
const CELL = 'max-md:block md:px-3 md:py-2 md:align-top';
const AREA_CELL = `${CELL} tabular md:text-right md:whitespace-nowrap`;

interface IAreasProps {
  readonly label: string;
  readonly ar: number | null | undefined;
  readonly kr: number | null | undefined;
}

const Areas = ({ label, ar, kr }: IAreasProps) => (
  <td className={AREA_CELL}>
    <span className="text-muted md:hidden">{label}: АР / КР </span>
    {(ar ?? kr ?? null) === null ? '—' : `${formatArea(ar)} / ${formatArea(kr)}`}
  </td>
);

interface IFloorRowProps {
  readonly floor: CadMonolithSourceFloorRead;
  readonly sheets: ReadonlyMap<string, CadMonolithSourceSheetRead>;
  readonly onOpen: IMonolithSourceReportProps['onOpen'];
}

const FloorRow = ({ floor, sheets, onOpen }: IFloorRowProps) => {
  const details = [...(floor.differences ?? []), ...(floor.warnings ?? [])];
  const pairs = floor.kr_sheets.flatMap((key) => sheets.get(key) ?? []);
  return (
    <tr className="border-t border-border max-md:block max-md:py-3">
      <td className={`${CELL} font-medium`}>
        {floor.label}
        {floor.typical && <span className="font-normal text-muted"> · по типовому листу</span>}
      </td>
      <td className={`${CELL} tabular md:text-right`}>
        <span className="text-muted md:hidden">Отметка </span>
        {formatMark(floor.level_mm)}
      </td>
      <td className={`${CELL} max-md:my-2`}>
        <StatusBadge tone={TONE[floor.outcome]}>{OUTCOME_LABEL[floor.outcome]}</StatusBadge>
      </td>
      <td className={`${CELL} min-w-0 [overflow-wrap:anywhere]`}>
        <p>{floor.reason}</p>
        <details>
          <summary className={`${SUMMARY} text-muted`}>
            {details.length > 0 ? `Подробно · ${details.length}` : 'Листы'}
          </summary>
          <ul className="flex flex-col gap-1">
            {details.map((row) => (
              <li key={row}>{row}</li>
            ))}
          </ul>
          <button
            type="button"
            className={LINK}
            onClick={() => onOpen(floor.revision_id, floor.page)}
          >
            Лист АР, стр. {floor.page}
          </button>
          {pairs.map((sheet) => (
            <button
              type="button"
              key={sheet.key}
              className={LINK}
              onClick={() => onOpen(sheet.revision_id, sheet.page)}
            >
              Лист КР, стр. {sheet.page}
              {sheet.accepted ? '' : ' · не принят'}
            </button>
          ))}
        </details>
      </td>
      <Areas label="Стены и колонны, м²" ar={floor.ar_verticals_m2} kr={floor.kr_verticals_m2} />
      <Areas label="Плита, м²" ar={floor.ar_slab_m2} kr={floor.kr_slab_m2} />
    </tr>
  );
};

/** Отчёт «АР и КР»: сходятся ли монолит АР и КР по этажам. Ни один итог он не меняет. */
export const MonolithSourceReport = ({ projectId, onOpen }: IMonolithSourceReportProps) => {
  const report = useMonolithSource(projectId);
  const [filter, setFilter] = useState<OutcomeFilter>('all');
  const data = report.data;
  const sections = useMemo(() => floorSections(data?.floors ?? [], filter), [data, filter]);
  const reasons = useMemo(() => (data ? unknownReasons(data) : []), [data]);
  const sheets = useMemo(
    () => new Map((data?.sheets ?? []).map((sheet) => [sheet.key, sheet])),
    [data],
  );
  const alone = (data?.sheets ?? []).filter((sheet) => sheet.state !== 'used');

  if (report.isPending) {
    return (
      <div className="p-4">
        <SkeletonRows rows={6} />
      </div>
    );
  }
  // Сбой повторного чтения прежний отчёт с экрана не убирает.
  if (!data) {
    return (
      <div className="p-4">
        <ErrorState
          title="Не удалось загрузить сравнение АР и КР"
          code={extractCode(report.error)}
          onRetry={() => void report.refetch()}
        />
      </div>
    );
  }
  const options = [
    { value: 'all' as const, label: `Все · ${data.floors.length}` },
    ...(['matched', 'diverged', 'unknown'] as const).map((value) => ({
      value,
      label: `${OUTCOME_LABEL[value]} · ${data[value]}`,
    })),
  ];
  return (
    <section
      aria-label="АР и КР"
      className="min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-contain px-3 py-4 text-sm md:px-4"
    >
      {report.isError && (
        <div className="mb-4 [&_button]:min-h-[44px]">
          <ErrorState
            title="Не удалось обновить сравнение АР и КР"
            code={extractCode(report.error)}
            onRetry={() => void report.refetch()}
          />
        </div>
      )}
      <MonolithSourceStatus projectId={projectId} report={data} />
      {data.notes.length > 0 && (
        <ul className="mt-3 flex max-w-[90ch] flex-col gap-1 text-muted [overflow-wrap:anywhere]">
          {data.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}
      {!data.computed_at ? null : data.floors.length === 0 ? (
        <div className="mt-4">
          <EmptyState title="Этажей для сравнения нет" compact />
        </div>
      ) : (
        <>
          <SegmentedControl
            label="Итог сравнения"
            layout="wrap"
            className="mt-4 [&>button]:min-h-[44px]"
            value={filter}
            options={options}
            onChange={setFilter}
          />
          {reasons.length > 0 && (filter === 'all' || filter === 'unknown') && (
            <details className="mt-2">
              <summary className={SUMMARY}>Почему не сравнить · причин: {reasons.length}</summary>
              <ul className="flex flex-col gap-1 pb-2">
                {reasons.map(([reason, count]) => (
                  <li key={reason}>
                    {reason} · этажей: {count}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {sections.length === 0 && <p className="mt-4 text-muted">Этажей с таким итогом нет.</p>}
          {sections.map((section) => (
            <table
              key={section.key}
              className="mt-5 relative w-full border-collapse text-left max-md:block md:table-fixed"
            >
              <caption className="pb-2 text-left text-md font-medium max-md:block">
                {section.label}
              </caption>
              <thead className="text-xs text-muted max-md:sr-only">
                <tr>
                  <th className="w-[14%] px-3 py-2 font-medium">Этаж</th>
                  <th className="w-[9%] px-3 py-2 text-right font-medium">Отметка</th>
                  <th className="w-[12%] px-3 py-2 font-medium">Итог</th>
                  <th className="px-3 py-2 font-medium">Причина</th>
                  <th className="w-[15%] px-3 py-2 text-right font-medium">
                    Стены и колонны, м²: АР / КР
                  </th>
                  <th className="w-[15%] px-3 py-2 text-right font-medium">Плита, м²: АР / КР</th>
                </tr>
              </thead>
              <tbody className="max-md:block">
                {section.floors.map((floor) => (
                  <FloorRow key={floor.key} floor={floor} sheets={sheets} onOpen={onOpen} />
                ))}
              </tbody>
            </table>
          ))}
        </>
      )}
      {alone.length > 0 && (
        <details className="mt-5 border-t border-border">
          <summary className={SUMMARY}>Листы КР без пары в АР · {alone.length}</summary>
          <ul className="flex flex-col pb-2">
            {alone.map((sheet) => (
              <li key={sheet.key} className="border-t border-border py-2 [overflow-wrap:anywhere]">
                <button
                  type="button"
                  className={LINK}
                  onClick={() => onOpen(sheet.revision_id, sheet.page)}
                >
                  {sheetName(sheet)}
                  {sheet.title ? ` · ${sheet.title}` : ''}
                </button>
                {sheet.reason && <p className="text-muted">{sheet.reason}</p>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
};
