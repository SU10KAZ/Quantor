'use client';

import type {
  ClashSeverity,
  VorElementContribution,
  VorObjectSourceRead,
  VorTraceEntryRead,
} from '@quantor/api-client';
import { useState, type FC, type ReactNode } from 'react';

import {
  Button,
  Dialog,
  DialogActions,
  ErrorState,
  SkeletonRows,
  StatusBadge,
} from '@/components/ui';
import { SheetLink } from '@/components/vor-fill/SheetLink';
import { vorErrorText } from '@/lib/cad/vor-queries';
import {
  isVorKrAr,
  resolutionSourceText,
  useVorItemTrace,
  useVorObjectTrace,
  VOR_FLAG_LABELS,
  VOR_KR_AR_LABELS,
  VOR_STATUS_BADGES,
  VOR_TRACE_LIMIT,
} from '@/lib/cad/vor-trace-queries';
import { extractCode } from '@/lib/errors';
import { OBJECT_KIND_LABELS, quantityText } from '@/lib/vor-fill/format';

/** Что открыли: позиция ВОР со всеми её объектами или один объект Quantor. */
export type VorTraceTarget =
  | { readonly kind: 'item'; readonly id: string; readonly title: string }
  | { readonly kind: 'object'; readonly groupKey: string; readonly title: string };

interface IVorTraceDrawerProps {
  readonly projectId: string;
  readonly target: VorTraceTarget;
  readonly open: boolean;
  readonly onClose: () => void;
}

const SEVERITY_LABELS: Readonly<Record<ClashSeverity, string>> = {
  blocker: 'критическая',
  major: 'значительная',
  minor: 'незначительная',
  info: 'справочная',
};

const DISCIPLINE_LABELS: Readonly<Record<VorElementContribution['discipline'], string>> = {
  KR: 'КР',
  AR: 'АР',
  COMMON: 'Общее',
};

const elevationText = (mm: number): string =>
  `отм. ${mm > 0 ? '+' : mm < 0 ? '−' : ''}${(Math.abs(mm) / 1000).toFixed(3).replace('.', ',')}`;

/** «Секция 2 · 5 этаж · отм. +12,300 · оси А–Б»: чего сервер не знает, того в строке нет. */
const placeText = (part: VorElementContribution): string => {
  const floor = part.storey_floor ?? null;
  return [
    part.building_key ? `здание ${part.building_key}` : null,
    part.section ? `секция ${part.section}` : null,
    part.storey_label ?? (floor === null ? 'этаж не определён' : `${floor} этаж`),
    typeof part.elevation_mm === 'number' ? elevationText(part.elevation_mm) : null,
    part.axes_label ? `оси ${part.axes_label}` : null,
  ]
    .filter((text) => text !== null)
    .join(' · ');
};

const sourceOf = (part: VorElementContribution): VorObjectSourceRead | null => {
  const page = part.page_index ?? null;
  if (!part.revision_id || page === null) return null;
  return {
    label: part.sheet_label ?? `Стр. PDF ${page + 1}`,
    revision_id: part.revision_id,
    job_id: part.job_id ?? null,
    page_index: page,
    view: part.view ?? null,
    note: null,
  };
};

const CopyGlobalId: FC<{ readonly value: string }> = ({ value }) => {
  const [copied, setCopied] = useState<'done' | 'failed' | null>(null);
  const copy = async (): Promise<void> => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied('done');
    } catch {
      setCopied('failed');
    }
  };
  return (
    <span className="inline-flex flex-wrap items-center gap-[var(--s-3)]">
      <span className="mono select-all [overflow-wrap:anywhere]">{value}</span>
      <Button
        compact
        aria-label={`Копировать GlobalId ${value}`}
        onClick={() => void copy()}
        className="max-md:min-h-[44px]"
      >
        Копировать
      </Button>
      {copied !== null && (
        <span role="status" className={copied === 'done' ? 'text-success' : 'text-danger'}>
          {copied === 'done' ? 'Скопировано' : 'Не удалось скопировать — выделите вручную'}
        </span>
      )}
    </span>
  );
};

const Line: FC<{ readonly label: string; readonly children: ReactNode }> = ({
  label,
  children,
}) => (
  <div className="flex flex-wrap gap-x-[var(--s-3)]">
    <dt className="text-muted">{label}:</dt>
    <dd className="m-0 min-w-0 [overflow-wrap:anywhere]">{children}</dd>
  </div>
);

const TraceEntry: FC<{
  readonly projectId: string;
  readonly entry: VorTraceEntryRead;
}> = ({ projectId, entry }) => {
  const part = entry.contribution;
  const status = entry.verification_status ?? null;
  const source = sourceOf(part);
  // Решение по этажу точнее решения по всей группе.
  const krAr = isVorKrAr(part.source_authority) ? part.source_authority : entry.kr_ar_status;
  const quantities = part.quantities ?? [];
  const clashes = part.clash_fingerprints ?? [];
  const remarks = part.open_remark_ids ?? [];
  const assumptions = part.assumption_ids ?? [];
  const flags = part.completeness_flags ?? [];
  const severity = part.max_clash_severity ?? null;
  return (
    <li className="flex flex-col gap-[var(--s-3)] border-t border-border py-[var(--s-5)] text-sm first:border-t-0">
      <div className="flex flex-wrap items-start gap-[var(--s-3)]">
        <span className="min-w-0 flex-1 basis-[200px] [overflow-wrap:anywhere]">
          <span className="font-medium text-text">{entry.title}</span>
          <span className="block text-muted">
            {OBJECT_KIND_LABELS[entry.kind]} · {DISCIPLINE_LABELS[part.discipline]}
          </span>
        </span>
        {status === null ? (
          <StatusBadge>Статус не определён</StatusBadge>
        ) : (
          <StatusBadge tone={VOR_STATUS_BADGES[status].tone}>
            {VOR_STATUS_BADGES[status].label}
          </StatusBadge>
        )}
      </div>
      <dl className="m-0 flex flex-col gap-[var(--s-2)]">
        <Line label="Место">{placeText(part)}</Line>
        <Line label="Лист">
          {source === null ? (
            'адреса на чертеже нет'
          ) : (
            <>
              <SheetLink projectId={projectId} source={source} groupKey={entry.group_key} />
              <span className="text-muted">
                {' '}
                стр. PDF {source.page_index + 1}
                {source.view === null ? '' : `, вид ${source.view}`}
              </span>
            </>
          )}
        </Line>
        <Line label="Вклад">
          {quantities.length === 0
            ? 'не определён'
            : quantities.map(({ value, unit }) => quantityText(value, unit)).join(' · ')}
        </Line>
        <Line label="GlobalId IFC">
          {part.global_id ? <CopyGlobalId value={part.global_id} /> : 'нет в выгрузке IFC'}
        </Line>
        {krAr && <Line label="КР/АР">{VOR_KR_AR_LABELS[krAr]}</Line>}
        {part.resolution_source && (
          <Line label="Источник величин">{resolutionSourceText(part.resolution_source)}</Line>
        )}
        {clashes.length > 0 && (
          <Line label="Коллизии">
            {clashes.length}
            {severity !== null && `, худшая ${SEVERITY_LABELS[severity]}`}
          </Line>
        )}
        {remarks.length > 0 && <Line label="Открытые замечания">{remarks.length}</Line>}
        {assumptions.length > 0 && <Line label="Допущения">{assumptions.join(', ')}</Line>}
        {flags.length > 0 && (
          <Line label="Требует внимания">
            {flags.map((flag) => VOR_FLAG_LABELS[flag]).join(', ')}
          </Line>
        )}
      </dl>
    </li>
  );
};

/**
 * Трассировка: от строки ВОР или объекта до листа и элемента IFC. Сервер собирает её по всему
 * проекту, поэтому запрос уходит только при открытом окне и читается страницами.
 */
export const VorTraceDrawer: FC<IVorTraceDrawerProps> = ({ projectId, target, open, onClose }) => {
  const [offset, setOffset] = useState(0);
  const params = { limit: VOR_TRACE_LIMIT, offset };
  const isItem = target.kind === 'item';
  const item = useVorItemTrace(projectId, isItem ? target.id : null, params, open && isItem);
  const object = useVorObjectTrace(
    projectId,
    isItem ? null : target.groupKey,
    params,
    open && !isItem,
  );
  const trace = isItem ? item : object;
  const { data } = trace;
  const turning = trace.isPlaceholderData;
  const last = data ? data.offset + data.entries.length : 0;

  let body: ReactNode;
  if (data && !trace.isError) {
    body =
      data.entries.length === 0 ? (
        <p className="m-0 text-sm text-muted">Элементов с происхождением нет</p>
      ) : (
        <ul aria-busy={turning} className="m-0 flex list-none flex-col p-0">
          {data.entries.map((entry, index) => (
            // У типового листа один элемент повторяется на этажах: ключ - место в выборке.
            <TraceEntry key={data.offset + index} projectId={projectId} entry={entry} />
          ))}
        </ul>
      );
  } else if (trace.isError) {
    body = (
      <ErrorState
        title="Трассировка не загрузилась"
        code={extractCode(trace.error)}
        description={vorErrorText(trace.error)}
        onRetry={() => void trace.refetch()}
      />
    );
  } else {
    body = <SkeletonRows rows={5} />;
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      size="lg"
      title={isItem ? 'Трассировка строки ВОР' : 'Трассировка объекта'}
      description={target.title}
      footer={
        <>
          {data && data.total > 0 && (
            <>
              <span className="tabular text-sm text-muted">
                {data.entries.length === 0 ? 0 : data.offset + 1}–{last} из {data.total}
              </span>
              <Button
                disabled={offset === 0 || turning}
                onClick={() => setOffset(Math.max(0, offset - VOR_TRACE_LIMIT))}
              >
                Назад
              </Button>
              <Button
                disabled={last >= data.total || turning}
                onClick={() => setOffset(offset + VOR_TRACE_LIMIT)}
              >
                Далее
              </Button>
            </>
          )}
          <DialogActions>
            <Button onClick={onClose}>Закрыть</Button>
          </DialogActions>
        </>
      }
    >
      {body}
    </Dialog>
  );
};
