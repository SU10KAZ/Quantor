'use client';

import type {
  ClashDecisionState,
  ClashItemRead,
  ClashReportRead,
  ClashSeverity,
} from '@quantor/api-client';
import { useId, useState, type FC, type FormEvent, type ReactNode } from 'react';

import {
  Button,
  EmptyState,
  ErrorState,
  SegmentedControl,
  SkeletonRows,
  StatusBadge,
  buttonClassName,
  type BadgeTone,
} from '@/components/ui';
import { ClearableInput } from '@/components/ui/ClearableInput';
import {
  CLASH_TYPE_LABELS,
  clashDownloads,
  clashMeasured,
  useCadClashes,
  useDismissClash,
  usePromoteClash,
} from '@/lib/cad/clashes-queries';
import { cadErrorText } from '@/lib/cad/errors';
import { CAD_REMARK_PERMISSION } from '@/lib/cad/remark-thread-queries';
import { extractCode } from '@/lib/errors';
import { useHasPermission } from '@/lib/session';

/**
 * Сохранённая сверка АР и КР (ADR-0080). Экран показывает готовый отчёт и записывает решение
 * человека по коллизии. Несверенные места всегда названы: пустой список не значит «коллизий нет».
 */

interface IPanelProps {
  readonly projectId: string;
}

interface ILabel {
  readonly label: string;
  readonly tone: BadgeTone;
}

const SEVERITIES: Readonly<Record<ClashSeverity, ILabel>> = {
  blocker: { label: 'Критическая', tone: 'danger' },
  major: { label: 'Существенная', tone: 'warning' },
  minor: { label: 'Незначительная', tone: 'neutral' },
  info: { label: 'Для сведения', tone: 'accent' },
};
const SEVERITY_ORDER: readonly ClashSeverity[] = ['blocker', 'major', 'minor', 'info'];

const DECISIONS: Readonly<Record<ClashDecisionState, ILabel>> = {
  draft: { label: 'Не проверено человеком', tone: 'neutral' },
  promoted: { label: 'Передано в замечания', tone: 'success' },
  dismissed: { label: 'Отклонено', tone: 'neutral' },
};

type SeverityFilter = ClashSeverity | 'all';

const SEVERITY_OPTIONS: readonly { value: SeverityFilter; label: string }[] = [
  { value: 'all', label: 'Все' },
  ...SEVERITY_ORDER.map((value) => ({ value, label: SEVERITIES[value].label })),
];

const UNKNOWN = 'не определено';
const NO_GUID = 'нет в IFC';
const FORBIDDEN: readonly string[] = ['PERMISSION_DENIED', 'WORKSPACE_FORBIDDEN'];
const PAGE = 50;
const FIELD =
  'h-[var(--h-ctl)] max-lg:h-[44px] w-full min-w-0 rounded-[var(--radius-sm)] border border-border-control bg-surface px-[var(--s-4)] text-base text-text md:text-sm';
const BANNER =
  'rounded-[var(--radius-sm)] border border-warning-soft bg-warning-soft p-[var(--s-4)] text-sm text-text';

const moment = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short' });

/* --------------------------------------------------------------------- решение */

interface IClashProps {
  readonly projectId: string;
  readonly clash: ClashItemRead;
}

const ClashActions: FC<IClashProps> = ({ projectId, clash }) => {
  const promote = usePromoteClash(projectId);
  const dismiss = useDismissClash(projectId);
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState('');
  const hintId = useId();
  const state = clash.decision_state ?? 'draft';
  const busy = promote.isPending || dismiss.isPending;
  const formOpen = asking && state !== 'dismissed';
  const error = promote.error ?? dismiss.error;
  const noPlace = !clash.ar_bbox_pt;
  const hint =
    state === 'promoted'
      ? 'Замечание по этой коллизии уже создано.'
      : noPlace
        ? 'Место на листе АР не определено: замечание поставить некуда.'
        : null;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const text = reason.trim();
    if (text === '' || busy) return;
    promote.reset();
    dismiss.mutate({ fingerprint: clash.clash_fingerprint, reason: text });
  };

  return (
    <div className="grid gap-[var(--s-3)]">
      <div className="flex flex-wrap items-center gap-[var(--s-3)]">
        <Button
          disabled={noPlace || state === 'promoted' || busy}
          loading={promote.isPending}
          aria-describedby={hint === null ? undefined : hintId}
          onClick={() => {
            dismiss.reset();
            promote.mutate(clash.clash_fingerprint);
          }}
        >
          Создать замечание
        </Button>
        <Button
          variant="ghost"
          disabled={state === 'dismissed' || busy}
          aria-expanded={formOpen}
          onClick={() => setAsking(!asking)}
        >
          Отклонить
        </Button>
        {hint !== null && (
          <span id={hintId} className="text-xs text-muted">
            {hint}
          </span>
        )}
      </div>
      {formOpen && (
        <form onSubmit={submit} className="flex flex-wrap items-center gap-[var(--s-3)]">
          <ClearableInput
            label="Причина отклонения"
            placeholder="Причина: почему это не коллизия"
            value={reason}
            disabled={busy}
            onChange={(event) => setReason(event.target.value)}
            onClear={() => setReason('')}
            wrapperClassName="min-w-0 flex-[1_1_220px]"
          />
          <Button
            type="submit"
            variant="danger"
            disabled={reason.trim() === '' || busy}
            loading={dismiss.isPending}
          >
            Подтвердить отклонение
          </Button>
        </form>
      )}
      {error !== null && (
        <p role="alert" className="text-xs text-danger">
          Решение не записано. {cadErrorText(error)}
        </p>
      )}
    </div>
  );
};

const ClashCard: FC<IClashProps & { readonly canDecide: boolean }> = ({
  projectId,
  clash,
  canDecide,
}) => {
  const title = CLASH_TYPE_LABELS[clash.clash_type];
  const severity = SEVERITIES[clash.severity];
  const decision = DECISIONS[clash.decision_state ?? 'draft'];
  const facts: readonly (readonly [string, string])[] = [
    ['Этаж', clash.floor_label],
    ['Оси', clash.axes_label ?? UNKNOWN],
    ['Измерено', clashMeasured(clash) ?? UNKNOWN],
    ['GlobalId АР', clash.global_id_ar ?? NO_GUID],
    ['GlobalId КР', clash.global_id_kr ?? NO_GUID],
  ];
  return (
    <li>
      <article
        aria-label={`${clash.clash_id}. ${title}`}
        className="grid gap-[var(--s-3)] py-[var(--s-5)] text-sm [overflow-wrap:anywhere]"
      >
        <div className="flex flex-wrap items-center gap-[var(--s-3)]">
          <span className="font-mono text-muted">{clash.clash_id}</span>
          <h3 className="font-medium text-text">{title}</h3>
          <StatusBadge tone={severity.tone}>{severity.label}</StatusBadge>
          <StatusBadge tone={decision.tone} dot={false}>
            {decision.label}
          </StatusBadge>
        </div>
        <p>{clash.description}</p>
        <dl className="grid gap-x-[var(--s-6)] gap-y-[var(--s-2)] md:grid-cols-2">
          {facts.map(([label, value]) => (
            <div key={label} className="flex min-w-0 flex-wrap gap-x-[var(--s-3)]">
              <dt className="text-muted">{label}</dt>
              <dd className="m-0 min-w-0 tabular-nums">{value}</dd>
            </div>
          ))}
        </dl>
        <p>Рекомендация: {clash.recommendation}</p>
        {canDecide && <ClashActions projectId={projectId} clash={clash} />}
      </article>
    </li>
  );
};

/* ----------------------------------------------------------------------- отчёт */

const Summary: FC<{ readonly report: ClashReportRead }> = ({ report }) => {
  const { summary, holds, computed_at: computedAt } = report;
  // Без сверенных этажей ноль читался бы как «коллизий нет».
  const count = (severity: ClashSeverity): string =>
    summary.confirmed === null ? UNKNOWN : String(summary.by_severity[severity] ?? 0);
  const floors = `Этажей сверено: ${summary.proven_floors}, не сверено: ${summary.held_floors}.`;
  const computed = computedAt ? moment.format(new Date(computedAt)) : UNKNOWN;
  return (
    <div className="grid gap-[var(--s-3)]">
      <ul aria-label="Сводка" className="flex flex-wrap gap-[var(--s-3)]">
        {SEVERITY_ORDER.map((severity) => (
          <li key={severity}>
            <StatusBadge tone={SEVERITIES[severity].tone}>
              {SEVERITIES[severity].label}: {count(severity)}
            </StatusBadge>
          </li>
        ))}
        <li>
          <StatusBadge tone={holds.length > 0 ? 'warning' : 'neutral'}>
            HOLD: {holds.length}
          </StatusBadge>
        </li>
      </ul>
      <p className="text-xs text-muted">{`${floors} Рассчитано: ${computed}`}</p>
    </div>
  );
};

interface IUncheckedProps {
  readonly title: string;
  readonly note: string;
  readonly open?: boolean;
  readonly rows: readonly Record<'floor_label' | 'group_key' | 'cause' | 'detail', string>[];
}

const Unchecked: FC<IUncheckedProps> = ({ title, note, open = false, rows }) => (
  <details open={open} className="min-w-0 border-t border-border">
    <summary className="flex min-h-[44px] cursor-pointer items-center text-sm font-medium">
      {title}
    </summary>
    <p className="text-xs text-muted">{note}</p>
    <ul aria-label={title} className="divide-y divide-border text-sm [overflow-wrap:anywhere]">
      {rows.map((row, index) => (
        <li key={index} className="py-[var(--s-3)]">
          <p className="font-medium">{`${row.floor_label}, ${row.group_key}`}</p>
          <p className="text-xs text-muted">{row.cause}</p>
          <p>{row.detail}</p>
        </li>
      ))}
    </ul>
  </details>
);

const Report: FC<IPanelProps & { readonly report: ClashReportRead }> = ({ projectId, report }) => {
  const canDecide = useHasPermission(CAD_REMARK_PERMISSION);
  const [severity, setSeverity] = useState<SeverityFilter>('all');
  const [type, setType] = useState('all');
  const [holdOnly, setHoldOnly] = useState(false);
  const [shown, setShown] = useState(PAGE);
  const { clashes, holds, skipped_checks: skipped, notes = [] } = report;
  const visible = clashes.filter(
    (clash) =>
      (severity === 'all' || clash.severity === severity) &&
      (type === 'all' || clash.clash_type === type),
  );
  const resetFilters = () => {
    setSeverity('all');
    setType('all');
  };
  const gaps = `Не сверено: ${holds.length}, пропущено проверок: ${skipped.length}. Отсутствие коллизии в этих местах не означает, что её нет.`;

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-[var(--s-4)]">
        <h2 className="text-lg font-semibold">Коллизии АР↔КР</h2>
        <div role="group" aria-label="Скачать отчёт" className="flex flex-wrap gap-[var(--s-3)]">
          {clashDownloads(projectId).map(({ label, href }) => (
            <a key={label} href={href} download className={buttonClassName()}>
              {label}
            </a>
          ))}
        </div>
      </div>
      {(holds.length > 0 || skipped.length > 0) && (
        <p role="note" className={BANNER}>
          <strong>Отчёт не является полной проверкой (HOLD_DO_NOT_GUESS).</strong> {gaps}
        </p>
      )}
      {report.stale && (
        <p role="note" className={BANNER}>
          Отчёт устарел: исходные данные изменились после расчёта.
        </p>
      )}
      <Summary report={report} />

      <div className="flex flex-wrap items-center gap-[var(--s-4)]">
        <SegmentedControl
          label="Важность"
          layout="wrap"
          value={severity}
          options={SEVERITY_OPTIONS.map((option) => ({ ...option, disabled: holdOnly }))}
          onChange={setSeverity}
        />
        <label className="flex min-w-0 flex-[0_1_340px] items-center gap-[var(--s-3)] text-sm">
          <span className="text-muted">Тип</span>
          <select
            aria-label="Тип коллизии"
            value={type}
            disabled={holdOnly}
            className={FIELD}
            onChange={(event) => setType(event.target.value)}
          >
            <option value="all">Все типы</option>
            {Object.entries(CLASH_TYPE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="flex min-h-[44px] cursor-pointer items-center gap-[var(--s-3)] text-sm">
          <input
            type="checkbox"
            checked={holdOnly}
            onChange={(event) => setHoldOnly(event.target.checked)}
            className="h-[18px] w-[18px] shrink-0 accent-[var(--accent)]"
          />
          Только не сверенные (HOLD)
        </label>
      </div>

      {!holdOnly && (
        <>
          {!canDecide && <p className="text-xs text-muted">Только просмотр</p>}
          {visible.length > 0 && (
            <ul aria-label="Коллизии" className="divide-y divide-border">
              {visible.slice(0, shown).map((clash) => (
                <ClashCard
                  key={clash.clash_fingerprint}
                  projectId={projectId}
                  clash={clash}
                  canDecide={canDecide}
                />
              ))}
            </ul>
          )}
          {visible.length > shown && (
            <Button className="justify-self-start" onClick={() => setShown(shown + PAGE)}>
              Показать ещё, всего {visible.length}
            </Button>
          )}
          {clashes.length === 0 && (
            <p className="text-sm text-muted">Подтверждённых коллизий в отчёте нет.</p>
          )}
          {clashes.length > 0 && visible.length === 0 && (
            <div className="flex flex-wrap items-center gap-[var(--s-4)] text-sm text-muted">
              <p>По этому фильтру коллизий нет</p>
              <Button onClick={resetFilters}>Сбросить фильтры</Button>
            </div>
          )}
        </>
      )}
      {holdOnly && holds.length === 0 && (
        <p className="text-sm text-muted">Не сверенных мест в отчёте нет.</p>
      )}

      {holds.length > 0 && (
        <Unchecked
          title={`Не сверено (HOLD_DO_NOT_GUESS): ${holds.length}`}
          note="Посадка листов АР и КР не доказана, коллизии здесь не выводятся."
          open={holdOnly}
          rows={holds.map((hold) => ({ ...hold, cause: hold.reason }))}
        />
      )}
      {!holdOnly && skipped.length > 0 && (
        <Unchecked
          title={`Пропущенные проверки (SKIPPED_NO_INPUT): ${skipped.length}`}
          note="Для проверки не хватило исходных данных."
          rows={skipped.map((check) => ({ ...check, cause: CLASH_TYPE_LABELS[check.clash_type] }))}
        />
      )}
      {notes.length > 0 && (
        <p className="min-w-0 text-xs text-muted [overflow-wrap:anywhere]">
          Примечания: {notes.join('; ')}
        </p>
      )}
      <footer className="border-t border-border pt-[var(--s-4)] text-xs text-muted">
        submission_ready=false. Автоматическая проверка не заменяет инженерную приёмку.
      </footer>
    </>
  );
};

export const ClashReportsPanel: FC<IPanelProps> = ({ projectId }) => {
  const query = useCadClashes(projectId, true);
  const code = query.isError ? extractCode(query.error) : null;
  const forbidden = code !== null && FORBIDDEN.includes(code);

  let content: ReactNode;
  if (query.isPending) {
    content = <SkeletonRows rows={6} />;
  } else if (code === 'NOT_FOUND') {
    content = (
      <EmptyState
        title="Отчёта о коллизиях пока нет"
        description="Сверка АР и КР по этому проекту ещё не рассчитана. Это не значит, что коллизий нет."
      />
    );
  } else if (query.isError) {
    content = (
      <ErrorState
        title={forbidden ? 'Нет доступа к отчёту о коллизиях' : 'Отчёт о коллизиях не загрузился'}
        code={code}
        description={cadErrorText(query.error)}
        onRetry={forbidden ? undefined : () => void query.refetch()}
      />
    );
  } else {
    content = <Report projectId={projectId} report={query.data} />;
  }

  return (
    <section
      aria-label="Коллизии АР и КР"
      className="touch-scope grid min-w-0 grid-cols-1 content-start gap-[var(--s-5)] bg-surface px-[var(--s-5)] py-[var(--s-5)] md:px-[var(--s-6)] lg:min-h-0 lg:flex-1 lg:overflow-y-auto lg:overscroll-contain"
    >
      {content}
    </section>
  );
};
