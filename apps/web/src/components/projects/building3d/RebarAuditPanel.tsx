'use client';

import { useMutation } from '@tanstack/react-query';
import { useId, useMemo, useState, type FC } from 'react';
import { z } from 'zod';

import { CadTabs } from '@/components/cad/CadTabs';
import { Button, StatusBadge, type BadgeTone } from '@/components/ui';
import { CSRF_HEADER, readCsrfToken } from '@/lib/csrf';
import { env } from '@/lib/env';

import {
  LAYERS,
  MAX_REQUEST_BYTES,
  RebarAuditForm,
  modeBRequest,
  type ModeBFormState,
  type RebarLayer,
} from './RebarAuditForm';

const DISCLAIMER =
  'Предварительная проверка армирования. Не является расчётом несущей способности и не заменяет расчёт и подпись ответственного конструктора. Зелёный цвет означает, что дефицит не выявлен, а не что прочность обеспечена.';
const NOT_CHECKED =
  'Поперечная сила, acrc2, acrc3, длительная ползучесть и нелинейные прогибы не проверяются.';

/* ------------------------------------------------------------------ ответ сервера */

// Пропавшее поле в ответе — ошибка. Нулём его заменять нельзя.
const text = z.string().regex(/\S/);
const identifier = text.max(256);
const count = z.int().nonnegative();
const value = z.number().nonnegative();
const color = z.enum(['red', 'yellow', 'green', 'grey']);
const masses = {
  deficit_tonnes: value,
  constructive_excess_tonnes: value,
  economic_excess_tonnes: value,
};
const cellSchema = z
  .strictObject({
    cell_id: z.string().min(1),
    area_m2: z.number().positive(),
    status: color,
    reasons: z.array(z.string()).min(1),
    as_prov_mm2_per_m: value.nullable(),
    as_req_mm2_per_m: value.nullable(),
    as_min_mm2_per_m: value.nullable(),
    as_governing_mm2_per_m: value.nullable(),
    k_a: value.nullable(),
    punching_util: value.nullable(),
    acrc1_mm: value.nullable(),
    deficit_kg_m2: value,
    constructive_excess_kg_m2: value,
    economic_excess_kg_m2: value,
    ...masses,
  })
  .refine((cell) => cell.status === 'grey' || !cell.reasons.includes('NO_DATA'));
const summarySchema = z.strictObject({
  total_cells: count,
  counts: z.record(color, count),
  area_m2: z.record(color, value),
  undefined_deficit_cells: count,
  ...masses,
});
const responseSchema = z.strictObject({
  revision_id: identifier,
  masks_job_id: identifier,
  slab_global_id: identifier,
  mode: z.enum(['mode_a_mitc4', 'mode_b_import']),
  rules_version: identifier,
  core_version: identifier,
  source_sha256: z
    .string()
    .regex(/^[a-f0-9]{64}$/)
    .nullable(),
  software: z.enum(['LIRA-SAPR', 'SCAD++']).nullable(),
  software_version: identifier.nullable(),
  submission_ready: z.literal(false),
  applied_gamma_f: z.number().min(1).max(2),
  applied_gamma_b: z.number().positive().max(1),
  applied_a_mm: z.number().positive(),
  legal_disclaimer: z.literal(DISCLAIMER),
  not_checked_scope_note: text,
  worker_exit_code: z.union([z.literal(0), z.literal(1)]),
  status: z.enum(['OK', 'HOLD', 'OUT_OF_LINEAR_RANGE', 'IMPORT_REJECTED']),
  issues: z.array(z.string()),
  cells: z.array(cellSchema),
  summary: summarySchema,
});

export type RebarAuditCell = z.infer<typeof cellSchema>;
export type RebarAuditSummary = z.infer<typeof summarySchema>;
export type RebarAuditResponse = z.infer<typeof responseSchema>;
type CellStatus = RebarAuditCell['status'];

const errorSchema = z.object({ detail: z.object({ message: z.string().min(1) }) });

const sendModeB = async (
  projectId: string,
  revisionId: string,
  form: ModeBFormState,
): Promise<RebarAuditResponse> => {
  const body = await modeBRequest(revisionId, form);
  const json = JSON.stringify(body);
  if (new Blob([json]).size > MAX_REQUEST_BYTES) {
    throw new Error('Размер запроса превышает 4 МБ. Уменьшите таблицу усилий.');
  }
  const token = readCsrfToken();
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  if (token) headers[CSRF_HEADER] = token;
  let response: Response;
  try {
    response = await fetch(
      `${env.apiBaseUrl}/api/v1/projects/${encodeURIComponent(projectId)}/rebar-audit/mode-b`,
      {
        method: 'POST',
        credentials: 'include',
        headers,
        body: json,
      },
    );
  } catch {
    throw new Error('Не удалось связаться с сервером');
  }
  const payload: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const known = errorSchema.safeParse(payload);
    throw new Error(
      known.success ? known.data.detail.message : `Данные не приняты (код ${response.status})`,
    );
  }
  const parsed = responseSchema.safeParse(payload);
  if (!parsed.success) throw new Error('Ответ сервера не распознан, результат не показан');
  const report = parsed.data;
  if (
    report.mode !== body.mode ||
    report.revision_id !== body.provenance.revision_id ||
    report.masks_job_id !== body.provenance.masks_job_id ||
    report.slab_global_id !== body.provenance.slab_global_id ||
    report.applied_gamma_f !== (body.metadata.includes_gamma_f ? 1 : body.apply_gamma_f) ||
    report.applied_gamma_b !== body.slab.gamma_b ||
    report.applied_a_mm !== body.slab.a_mm ||
    report.software !== body.metadata.software ||
    report.software_version !== body.metadata.software_version ||
    report.source_sha256 === null
  ) {
    throw new Error('Отчёт не соответствует исходным данным проверки');
  }
  return report;
};

/* ---------------------------------------------------------------------- результат */

interface IStatusView {
  readonly label: string;
  readonly tone: BadgeTone;
  /** Порядок в списке: сначала то, что требует внимания. */
  readonly rank: number;
}

const STATUSES: Readonly<Record<CellStatus, IStatusView>> = {
  red: { label: 'Дефицит / критическое', tone: 'danger', rank: 0 },
  yellow: { label: 'Малый запас', tone: 'warning', rank: 1 },
  grey: { label: 'Не проверено', tone: 'neutral', rank: 2 },
  green: { label: 'Дефицит не выявлен', tone: 'success', rank: 3 },
};
const STATUS_ORDER: readonly CellStatus[] = ['red', 'yellow', 'grey', 'green'];
const PAGE = 100;

const number = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 3 });
const parameter = (input: number): string => String(input).replace('.', ',');
const area = (mm2: number | null): string =>
  mm2 === null ? 'не определено' : `${number.format(mm2 / 100)} см²/м`;

/** Проверки, из-за которых ячейка красная или жёлтая. Причины — тексты ядра `traffic_light.py`. */
const cellChecks = ({ status, reasons, punching_util }: RebarAuditCell): readonly string[] => {
  if (status !== 'red' && status !== 'yellow') return [];
  const has = (text: string): boolean => reasons.some((reason) => reason.includes(text));
  const checks: string[] = [];
  if ((punching_util ?? 0) > 1 || has('Продавливание')) checks.push('продавливание');
  if (has('Трещины')) checks.push('трещины');
  if (has('хрупкого разрушения')) checks.push('ξ > ξR');
  if (has('alpha_m')) checks.push('αm > αR');
  return checks;
};

const CellItem: FC<{ readonly cell: RebarAuditCell }> = ({ cell }) => {
  const { label, tone } = STATUSES[cell.status];
  const grey = cell.status === 'grey';
  const undefinedDeficit = cell.status === 'red' && cell.as_governing_mm2_per_m === null;
  const reasons = cell.reasons.filter((reason) => reason !== 'NO_DATA');
  return (
    <li className="grid gap-[var(--s-2)] py-[var(--s-4)] [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-center gap-[var(--s-3)]">
        <span className="font-mono text-text">{cell.cell_id}</span>
        <StatusBadge tone={tone}>{label}</StatusBadge>
        {grey && <StatusBadge dot={false}>NO_DATA</StatusBadge>}
        {cellChecks(cell).map((check) => (
          <StatusBadge key={check} tone={tone} dot={false}>
            {check}
          </StatusBadge>
        ))}
      </div>
      {reasons.length > 0 && <p>{reasons.join('; ')}</p>}
      {undefinedDeficit && <p className="font-medium text-danger">Дефицит не определён</p>}
      {!grey && (
        <p className="tabular-nums">
          Заложено {area(cell.as_prov_mm2_per_m)}, требуется {area(cell.as_governing_mm2_per_m)}
          {cell.k_a !== null && `, запас ${number.format(cell.k_a)}`}
          {cell.acrc1_mm !== null && `, acrc1 ${number.format(cell.acrc1_mm)} мм`}
          {cell.deficit_kg_m2 > 0 && `, дефицит ${number.format(cell.deficit_kg_m2)} кг/м²`}
        </p>
      )}
      {!grey && cell.constructive_excess_kg_m2 + cell.economic_excess_kg_m2 > 0 && (
        <p className="tabular-nums">
          Избыток: конструктивный {number.format(cell.constructive_excess_kg_m2)} кг/м²,
          экономический {number.format(cell.economic_excess_kg_m2)} кг/м²
        </p>
      )}
    </li>
  );
};

// Воркер пишет «элемент:направление». В имени самого элемента тоже возможны двоеточия.
const cellsForLayer = (cells: readonly RebarAuditCell[], layer: RebarLayer) => {
  const selected: RebarAuditCell[] = [];
  for (const cell of cells) {
    const suffix = cell.cell_id.slice(cell.cell_id.lastIndexOf(':') + 1);
    if (!LAYERS.some(({ id }) => id === suffix)) return { rows: [...cells], fallback: true };
    if (suffix === layer) selected.push(cell);
  }
  return { rows: selected, fallback: false };
};

const LayerCells: FC<{ cells: readonly RebarAuditCell[]; layer: RebarLayer }> = ({
  cells,
  layer,
}) => {
  const [shown, setShown] = useState(PAGE);
  const { rows, fallback } = useMemo(() => {
    const selection = cellsForLayer(cells, layer);
    selection.rows.sort((a, b) => STATUSES[a.status].rank - STATUSES[b.status].rank);
    return selection;
  }, [cells, layer]);
  if (rows.length === 0) return <p>В этом слое нет проверенных ячеек.</p>;
  return (
    <>
      {fallback && (
        <p className="font-medium text-warning">
          Слой части ячеек не определён. На каждой вкладке показаны все ячейки.
        </p>
      )}
      <ul aria-label="Ячейки слоя" className="divide-y divide-border">
        {rows.slice(0, shown).map((cell) => (
          <CellItem key={cell.cell_id} cell={cell} />
        ))}
      </ul>
      {rows.length > shown && (
        <Button className="min-h-[44px]" onClick={() => setShown(shown + PAGE)}>
          Показать ещё, всего {rows.length}
        </Button>
      )}
    </>
  );
};

const Summary: FC<{ readonly result: RebarAuditResponse }> = ({ result }) => {
  const { summary } = result;
  const checkedM2 = summary.area_m2.red + summary.area_m2.yellow + summary.area_m2.green;
  const undefinedCells = summary.undefined_deficit_cells;
  // Ничего не проверено — массы неизвестны, а не равны нулю.
  const excess = (tonnes: number): string =>
    checkedM2 > 0
      ? `${number.format((tonnes * 1000) / checkedM2)} кг/м² · ${number.format(tonnes)} т`
      : 'Не определено';
  let deficit = checkedM2 > 0 ? `${number.format(summary.deficit_tonnes)} т` : 'Не определено';
  if (undefinedCells > 0) {
    deficit = `Дефицит не определён, ячеек: ${undefinedCells}`;
    if (summary.deficit_tonnes > 0) {
      deficit += `. В остальных: ${number.format(summary.deficit_tonnes)} т`;
    }
  }
  const rows = [
    { label: 'Дефицит', value: deficit },
    { label: 'Конструктивный избыток', value: excess(summary.constructive_excess_tonnes) },
    { label: 'Экономический избыток', value: excess(summary.economic_excess_tonnes) },
  ];
  return (
    <section aria-label="Сводка армирования" className="grid gap-[var(--s-3)]">
      <h5 className="text-sm font-medium text-text">Сводка оптимизации</h5>
      <p className="tabular-nums">
        γf = {parameter(result.applied_gamma_f)} · γb = {parameter(result.applied_gamma_b)} · a ={' '}
        {parameter(result.applied_a_mm)} мм
      </p>
      <p className="font-medium text-warning">
        Отдельно от ВОР и объёмов (не входит в Measurement / ExpectedQuantity)
      </p>
      <ul aria-label="Ячейки по статусам" className="flex flex-wrap gap-[var(--s-3)]">
        {STATUS_ORDER.filter((status) => summary.counts[status] > 0).map((status) => (
          <li key={status}>
            <StatusBadge tone={STATUSES[status].tone}>
              {STATUSES[status].label}: {summary.counts[status]}
            </StatusBadge>
          </li>
        ))}
      </ul>
      <dl className="grid gap-[var(--s-2)]">
        {rows.map(({ label, value }) => (
          <div key={label} className="flex flex-wrap justify-between gap-x-[var(--s-5)]">
            <dt>{label}</dt>
            <dd className="m-0 text-text tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      <p>кг/м² — среднее по проверенной площади всех слоёв.</p>
    </section>
  );
};

const AUDIT_STATUS = {
  OK: 'Таблица обработана',
  HOLD: 'Проверка приостановлена',
  OUT_OF_LINEAR_RANGE: 'Превышены границы линейного расчёта',
  IMPORT_REJECTED: 'Таблица отклонена',
} as const;

const Report: FC<{ result: RebarAuditResponse }> = ({ result }) => (
  <div className="grid min-w-0 gap-[var(--s-3)] [overflow-wrap:anywhere]">
    <div
      role={result.worker_exit_code === 0 ? 'status' : 'alert'}
      className={result.worker_exit_code === 0 ? 'text-text' : 'text-warning'}
    >
      <p className="font-medium">{AUDIT_STATUS[result.status]}</p>
      {result.issues.map((issue, index) => (
        <p key={index}>{issue}</p>
      ))}
    </div>
    <details>
      <summary className="cursor-pointer py-3.5 text-text">Исходные данные проверки</summary>
      <p>
        Ревизия {result.revision_id} · задание масок {result.masks_job_id}
      </p>
      <p>GlobalId плиты {result.slab_global_id}</p>
      <p>
        {result.software} {result.software_version} · правила {result.rules_version} · ядро{' '}
        {result.core_version}
      </p>
      <p className="font-mono">SHA-256 {result.source_sha256}</p>
      <p>
        {result.status} · код завершения {result.worker_exit_code}
      </p>
    </details>
    {result.summary.total_cells > 0 && <Summary result={result} />}
  </div>
);

interface IRebarAuditPanelProps {
  readonly projectId: string;
  readonly revisionId: string;
  readonly masksJobId?: string;
}

/** Светофор армирования (ADR-0079), режим Б. Монтируется только при флаге `cad.rebar_audit`. */
export const RebarAuditPanel: FC<IRebarAuditPanelProps> = ({
  projectId,
  revisionId,
  masksJobId,
}) => {
  const uid = useId();
  const [layer, setLayer] = useState<RebarLayer>('x_top');
  const audit = useMutation({
    mutationFn: (form: ModeBFormState) => sendModeB(projectId, revisionId, form),
  });
  const result = audit.data;
  return (
    <section
      aria-label="Светофор армирования"
      className="touch-scope grid min-w-0 gap-[var(--s-5)] border-t border-border pt-[var(--s-5)]"
    >
      <div className="flex flex-wrap items-center gap-[var(--s-3)]">
        <h4 className="text-sm font-medium text-text">Светофор армирования</h4>
        <StatusBadge tone="warning">Не для экспертизы</StatusBadge>
      </div>
      <div
        role="note"
        aria-label="Ограничения проверки"
        className="grid gap-[var(--s-3)] rounded-md border border-warning/40 bg-warning/5 p-2.5 text-warning"
      >
        <p className="font-medium">{DISCLAIMER}</p>
        <p>{NOT_CHECKED}</p>
        {result && result.not_checked_scope_note !== NOT_CHECKED && (
          <p>{result.not_checked_scope_note}</p>
        )}
      </div>

      <RebarAuditForm
        masksJobId={masksJobId}
        pending={audit.isPending}
        submitted={result && audit.variables}
        onSubmit={audit.mutate}
      />
      {audit.isError && (
        <p role="alert" className="text-danger [overflow-wrap:anywhere]">
          {audit.error.message}
        </p>
      )}
      {result && <Report result={result} />}
      <CadTabs
        idPrefix={uid}
        label="Слои армирования"
        tabs={LAYERS}
        active={layer}
        onChange={setLayer}
      >
        {result ? (
          <LayerCells key={layer} cells={result.cells} layer={layer} />
        ) : (
          <p>Не проверено: загрузите усилия и армирование.</p>
        )}
      </CadTabs>
    </section>
  );
};
