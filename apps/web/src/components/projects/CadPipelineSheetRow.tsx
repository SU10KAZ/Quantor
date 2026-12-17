import type { CadMonolithSheetRead, CadPipelineSheetRead } from '@quantor/api-client';
import { useId, useState, type FC } from 'react';

import { type BadgeTone, Button, ButtonLink, cx, StatusBadge } from '@/components/ui';
import { IconChevronRight } from '@/components/ui/icons';
import { formatFloorTitle, formatFloorTitleFull } from '@/lib/cad/floor-title';
import {
  isAutoScaleUnconfirmed,
  MAIN_STEP_KEYS,
  MAIN_STEP_TOTAL,
  PIPELINE_STEP_LABELS,
  sheetProgress,
  sheetQualityBadge,
  sheetStaleHint,
  sheetStaleTexts,
  sheetSteps,
  sheetSummary,
  sheetUpdateBadge,
  type IPipelineStep,
  type PipelineStepKey,
  type PipelineStepState,
} from '@/lib/cad/pipeline';
import { PIPELINE_STATE_WORDS } from '@/lib/cad/pipeline-view';
import { workspaceCadHref } from '@/lib/cad/workspace-url';

import {
  CadMonolithMaskPreview,
  monolithCompactSummary,
  monolithStatusBadge,
} from './CadMonolithSection';
import { CadPipelineSheetControls } from './CadPipelineSheetControls';

/**
 * Лист в панели «Обработка»: итог одной строкой, дорожка шагов конвейера и переход в рабочую
 * область на вкладку CAD. Нажатие на шапку раскрывает управление шагами (запуск, повтор, причина
 * отказа). Необязательный 3D DXF в дорожку не входит и показан отдельной меткой. Слева -
 * чекбокс выбора для массового запуска: отдельная тап-цель, строку не раскрывает.
 */

export interface ICadPipelineSheetRowProps {
  readonly projectId: string;
  readonly revisionId: string;
  readonly sheet: CadPipelineSheetRead;
  /** Данные маскирования конструктива КР (монолит) по листу, если есть. */
  readonly monolith?: CadMonolithSheetRead | null;
  /** Позиция листа в рабочей области (с 1). */
  readonly position: number;
  /** Лист выбран для массового запуска. */
  readonly selected: boolean;
  /** Лист доступен массовому запуску; иначе чекбокс неактивен. */
  readonly selectable: boolean;
  readonly onSelectedChange: (checked: boolean) => void;
}

type MetaPillTone = 'success' | 'warning' | 'neutral';

interface IMetaIndicator {
  readonly label: string;
  readonly tone: MetaPillTone;
}

const META_PILL_STYLES: Readonly<Record<MetaPillTone, string>> = {
  success: 'border-success/35 bg-success/10 text-success',
  warning: 'border-warning/40 bg-warning/10 text-warning',
  neutral: 'border-border bg-surface-muted/60 text-muted',
};

const scaleIndicator = (
  sheet: CadPipelineSheetRead,
  monolith: CadMonolithSheetRead | null,
): IMetaIndicator => {
  if (monolith?.has_masks) return { label: 'Масштаб: оси', tone: 'success' };
  if (sheet.calibrated || (sheet.convert !== null && sheet.scale_source === 'auto')) {
    return {
      label: sheet.scale_source === 'auto' ? 'Масштаб: авто' : 'Масштаб: ручной',
      tone: 'success',
    };
  }
  return {
    label: 'Нет масштаба',
    tone: isAutoScaleUnconfirmed(sheet) ? 'warning' : 'neutral',
  };
};

const geometryIndicator = (
  sheet: CadPipelineSheetRead,
  monolith: CadMonolithSheetRead | null,
): IMetaIndicator => {
  const hasCad = sheet.convert?.status === 'succeeded';
  const hasMask = Boolean(monolith?.has_masks);
  if (hasCad && hasMask) return { label: 'CAD + маска КР', tone: 'success' };
  if (hasCad) return { label: 'Отрисован: CAD', tone: 'success' };
  if (hasMask && monolith) {
    return {
      label:
        monolith.extraction_mode === 'revit_raster_tiles'
          ? 'Отрисован: КР (растр)'
          : 'Отрисован: КР (вектор)',
      tone: 'success',
    };
  }
  return { label: 'Не отрисован', tone: 'neutral' };
};

const FLOOR3D_BADGES: Partial<Record<PipelineStepState, { tone: BadgeTone; label: string }>> = {
  queued: { tone: 'accent', label: '3D DXF: в очереди' },
  running: { tone: 'accent', label: '3D DXF…' },
  done: { tone: 'success', label: '3D DXF готов' },
  failed: { tone: 'danger', label: '3D DXF: ошибка' },
};

const isFinished = (state: PipelineStepState): boolean => state === 'done' || state === 'skipped';

const NODE_STYLES: Readonly<Record<PipelineStepState, string>> = {
  done: 'bg-success text-surface border border-success',
  queued: 'border-2 border-dashed border-accent bg-accent-soft/70 text-accent',
  running: 'border-2 border-accent bg-accent-soft text-accent',
  review: 'bg-warning text-surface border border-warning',
  failed: 'bg-danger text-surface border border-danger',
  todo: 'border-2 border-border-control bg-surface text-muted',
  blocked: 'border border-border bg-surface-muted/60 text-muted opacity-55',
  skipped: 'border border-dashed border-border-strong bg-surface text-muted',
};

const ICON_PROPS = {
  viewBox: '0 0 16 16',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 2.2,
  strokeLinecap: 'round',
  strokeLinejoin: 'round',
  'aria-hidden': true,
  className: 'size-3',
} as const;

const StepNodeIcon: FC<{ readonly state: PipelineStepState }> = ({ state }) => {
  switch (state) {
    case 'done':
      return (
        <svg {...ICON_PROPS}>
          <path d="M3.5 8.5l3 3 6-7" />
        </svg>
      );
    case 'review':
      return (
        <svg {...ICON_PROPS}>
          <path d="M8 3.5v5.5M8 12.2v.01" />
        </svg>
      );
    case 'failed':
      return (
        <svg {...ICON_PROPS}>
          <path d="M4.5 4.5l7 7M11.5 4.5l-7 7" />
        </svg>
      );
    case 'skipped':
      return (
        <svg {...ICON_PROPS}>
          <path d="M4.5 8h7" />
        </svg>
      );
    case 'queued':
      return (
        <svg {...ICON_PROPS}>
          <path d="M8 4.2v4.1l2.4 1.4" />
        </svg>
      );
    case 'running':
      return (
        <>
          <span
            aria-hidden="true"
            className="pointer-events-none absolute -inset-1 rounded-full bg-accent/25 motion-safe:animate-ping"
          />
          <svg
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth={2}
            strokeLinecap="round"
            aria-hidden="true"
            className="size-3.5 motion-safe:animate-spin"
          >
            <path d="M8 2a6 6 0 0 1 6 6" />
          </svg>
        </>
      );
    default:
      return null;
  }
};

const PersonIcon: FC = () => (
  <svg
    viewBox="0 0 16 16"
    fill="currentColor"
    aria-hidden="true"
    className="size-2.5 flex-none text-muted"
  >
    <circle cx="8" cy="5" r="3" />
    <path d="M2 14.5c0-3 2.7-5 6-5s6 2 6 5z" />
  </svg>
);

const stepNeedsHumanIcon = (step: IPipelineStep): boolean => {
  if (step.key === 'approval' || step.key === 'routes') return true;
  return step.key === 'calibration' && step.detail === 'нужна ручная калибровка';
};

const monolithWallsState = (status: string): PipelineStepState => {
  switch (status) {
    case 'ready':
    case 'approved':
      return 'done';
    case 'needs_review':
      return 'review';
    case 'failed':
      return 'failed';
    case 'pending':
      return 'queued';
    default:
      return 'todo';
  }
};

const monolithApprovalState = (status: string): PipelineStepState => {
  if (status === 'approved') return 'done';
  if (status === 'ready' || status === 'needs_review') return 'review';
  return 'todo';
};

const monolithSteps = (monolith: CadMonolithSheetRead): IPipelineStep[] => {
  const step = (
    key: PipelineStepKey,
    state: PipelineStepState,
    detail: string | null = null,
  ): IPipelineStep => ({
    key,
    label: PIPELINE_STEP_LABELS[key],
    state,
    detail,
    jobId: null,
  });

  const convertDetail = monolith.extraction_mode === 'revit_raster_tiles' ? 'растр' : 'вектор';

  return [
    step('calibration', 'done', 'оси'),
    step('convert', 'done', convertDetail),
    step('walls', monolithWallsState(monolith.mask_status), 'маска'),
    step('zones', 'skipped'),
    step('approval', monolithApprovalState(monolith.mask_status)),
    step('routes', 'skipped'),
  ];
};

const stepSublabel = (
  step: IPipelineStep,
): { text: string; tone: 'success' | 'warning' | 'muted' } | null => {
  if (step.state === 'running' && step.detail !== null && step.detail.endsWith('%')) {
    return { text: step.detail, tone: 'muted' };
  }
  if (step.key === 'calibration') {
    if (step.detail === 'оси') return { text: 'оси', tone: 'success' };
    if (step.detail === 'Масштаб: авто') return { text: 'авто', tone: 'success' };
    if (step.detail === 'нужна ручная калибровка') return { text: 'вручную', tone: 'warning' };
    if (step.state === 'todo') return { text: 'авто / ручн.', tone: 'muted' };
  }
  if (step.key === 'convert' && (step.detail === 'вектор' || step.detail === 'растр')) {
    return { text: step.detail, tone: 'success' };
  }
  if (step.key === 'walls' && step.detail === 'маска') {
    return {
      text: 'маска',
      tone: step.state === 'done' ? 'success' : step.state === 'review' ? 'warning' : 'muted',
    };
  }
  return null;
};

const SheetPipelineStepper: FC<{ readonly steps: readonly IPipelineStep[] }> = ({ steps }) => {
  const track = steps.filter((step) =>
    (MAIN_STEP_KEYS as readonly PipelineStepKey[]).includes(step.key),
  );
  const current = track.find((step) => !isFinished(step.state)) ?? null;

  return (
    <div className="@container w-full cursor-pointer select-none">
      <ol className="m-0 grid list-none grid-cols-6 gap-0 p-0" aria-label="Шаги конвейера">
        {track.map((step, index) => {
          const previous = index > 0 ? track[index - 1] : null;
          const prevDone =
            previous !== null && previous !== undefined && isFinished(previous.state);
          const isCurrent = current !== null && current.key === step.key;
          const isActiveStep = step.state === 'running' || step.state === 'queued';
          const human = stepNeedsHumanIcon(step);
          const sub = stepSublabel(step);
          const title = `${step.label}: ${PIPELINE_STATE_WORDS[step.state]}${
            step.detail ? ` · ${step.detail}` : ''
          }`;

          return (
            <li
              key={step.key}
              title={title}
              aria-current={isCurrent ? 'step' : undefined}
              className="relative flex min-w-0 flex-col items-center"
            >
              <div className="relative flex h-6 w-full items-center justify-center">
                {previous && (
                  <span
                    aria-hidden="true"
                    className={cx(
                      'absolute top-1/2 right-1/2 h-[2px] w-full -translate-y-1/2',
                      prevDone ? (isActiveStep ? 'bg-accent/70' : 'bg-success') : 'bg-border',
                    )}
                  />
                )}
                <span
                  className={cx(
                    'relative z-10 flex size-6 flex-none items-center justify-center rounded-full transition-colors',
                    NODE_STYLES[step.state],
                  )}
                >
                  <StepNodeIcon state={step.state} />
                </span>
              </div>

              <span className="mt-1.5 flex max-w-full flex-col items-center px-0.5 text-center text-[11px] leading-tight @max-[399px]:sr-only">
                <span
                  className={cx(
                    'inline-flex max-w-full items-center justify-center gap-0.5 [overflow-wrap:anywhere]',
                    isCurrent ? 'font-semibold text-text' : 'text-muted',
                  )}
                >
                  {human && <PersonIcon />}
                  <span className="line-clamp-2">{step.label}</span>
                </span>
                {human && <span className="sr-only"> — действие человека</span>}
                {sub && (
                  <span
                    className={cx(
                      'mt-0.5 text-[10px] leading-none',
                      sub.tone === 'success' && 'font-medium text-success',
                      sub.tone === 'warning' && 'font-medium text-warning',
                      sub.tone === 'muted' && 'text-muted',
                    )}
                  >
                    {sub.text}
                  </span>
                )}
              </span>
              <span className="sr-only">: {PIPELINE_STATE_WORDS[step.state]}</span>
            </li>
          );
        })}
      </ol>
      {current && (
        <p
          aria-hidden="true"
          className="m-0 mt-1 hidden text-center text-[11px] leading-tight font-semibold @max-[399px]:block"
        >
          {current.label}
          {current.detail ? (
            <span className="font-normal text-muted"> · {current.detail}</span>
          ) : null}
        </p>
      )}
    </div>
  );
};

export const CadPipelineSheetRow: FC<ICadPipelineSheetRowProps> = ({
  projectId,
  revisionId,
  sheet,
  monolith = null,
  position,
  selected,
  selectable,
  onSelectedChange,
}) => {
  const [open, setOpen] = useState(false);
  const [maskOpen, setMaskOpen] = useState(false);
  const panelId = useId();
  const steps = monolith ? monolithSteps(monolith) : sheetSteps(sheet);
  const summary = monolith ? monolithStatusBadge(monolith.mask_status) : sheetSummary(sheet);
  const progress = monolith
    ? {
        done: steps.filter(
          (step) =>
            (MAIN_STEP_KEYS as readonly PipelineStepKey[]).includes(step.key) &&
            isFinished(step.state),
        ).length,
        total: MAIN_STEP_TOTAL,
      }
    : sheetProgress(sheet);
  const monolithSummaryText = monolith ? monolithCompactSummary(monolith) : '';
  const scaleMeta = scaleIndicator(sheet, monolith);
  const geometryMeta = geometryIndicator(sheet, monolith);
  const updateBadge = sheetUpdateBadge(sheet);
  const qualityBadge = sheetQualityBadge(sheet);
  const stale = sheetStaleTexts(sheet);
  const staleHint = sheetStaleHint(sheet);
  const failed = steps.find((step) => step.state === 'failed' && step.key !== 'floor3d');
  const failedDetail = monolith ? null : (failed?.detail ?? null);
  const floor3d = steps.find((step) => step.key === 'floor3d');
  const floor3dBadge = floor3d ? FLOOR3D_BADGES[floor3d.state] : undefined;
  const sheetName = `Лист ${sheet.page_label ?? sheet.page_index + 1}`;
  // Главное - этаж по заголовку плана или наименование листа; номер листа - серой подписью ниже.
  const floorTitle = formatFloorTitle(sheet.floor_title, '');
  const name = floorTitle || sheet.title || sheetName;
  const subtitle =
    name === sheetName ? null : [sheetName, floorTitle && sheet.title].filter(Boolean).join(' · ');

  const toggle = () => setOpen((value) => !value);

  const href = workspaceCadHref(projectId, {
    revision: revisionId,
    position,
    job: sheet.convert?.job_id ?? null,
    view: null,
  });

  return (
    <li
      className={cx(
        'flex flex-col gap-[var(--s-3)] border-b border-border px-[var(--s-2)] py-[var(--s-4)] transition-colors last:border-b-0',
        open && 'rounded-[var(--radius-sm)] bg-surface-muted/25',
        !open && selected && 'bg-accent-soft/20',
      )}
    >
      <div className="flex items-center gap-[var(--s-3)]">
        <label className="flex size-[44px] flex-none cursor-pointer items-center justify-center">
          <input
            type="checkbox"
            aria-label={`Выбрать лист ${sheet.page_label ?? sheet.page_index + 1}`}
            checked={selected}
            disabled={!selectable}
            onChange={(event) => onSelectedChange(event.target.checked)}
            className="size-5 accent-accent"
          />
        </label>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={panelId}
          onClick={toggle}
          className="group flex min-h-[44px] min-w-0 flex-1 items-center gap-[var(--s-3)] text-left"
        >
          <IconChevronRight
            className={cx(
              'flex-none text-muted transition-transform duration-150 group-hover:text-text motion-reduce:transition-none',
              open && 'rotate-90 text-text',
            )}
          />
          {/* Слева - этаж и лист, справа ровной колонкой - состояние: строки читаются сверху вниз. */}
          <span className="flex min-w-0 flex-1 items-center gap-[var(--s-4)]">
            <span className="flex min-w-0 flex-1 flex-col">
              <span
                className="text-sm font-medium text-text [overflow-wrap:anywhere]"
                title={formatFloorTitleFull(sheet.floor_title) ?? undefined}
              >
                {name}
              </span>
              {subtitle && (
                <span className="text-xs text-muted [overflow-wrap:anywhere]">{subtitle}</span>
              )}
              {monolithSummaryText && (
                <span className="text-xs text-muted [overflow-wrap:anywhere]">
                  {monolithSummaryText}
                </span>
              )}
              <span className="mt-1 flex flex-wrap items-center gap-1.5">
                <span
                  className={cx(
                    'inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] leading-tight font-medium',
                    META_PILL_STYLES[scaleMeta.tone],
                  )}
                >
                  {scaleMeta.label}
                </span>
                <span
                  className={cx(
                    'inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] leading-tight font-medium',
                    META_PILL_STYLES[geometryMeta.tone],
                  )}
                >
                  {geometryMeta.label}
                </span>
              </span>
            </span>
            <span className="flex max-w-[55%] flex-none flex-wrap items-center justify-end gap-[var(--s-2)]">
              <StatusBadge tone={summary.tone} wrap>
                {summary.label}
              </StatusBadge>
              {updateBadge && (
                <span title={updateBadge.hint}>
                  <StatusBadge tone={updateBadge.tone} wrap>
                    {updateBadge.label}
                  </StatusBadge>
                </span>
              )}
              {qualityBadge && (
                <span title={qualityBadge.reasons.join('; ')}>
                  <StatusBadge tone="warning" wrap>
                    {qualityBadge.label}
                  </StatusBadge>
                </span>
              )}
              {stale.length > 0 && (
                <span title={[staleHint, ...stale].join(' · ')}>
                  <StatusBadge tone="neutral" wrap>
                    устарел
                  </StatusBadge>
                </span>
              )}
              <span
                className="font-mono text-xs text-muted tabular"
                title="Завершено основных шагов конвейера"
              >
                {`${progress.done} из ${progress.total}`}
              </span>
            </span>
          </span>
        </button>
        {monolith && (
          <Button
            type="button"
            compact
            variant={maskOpen ? 'default' : 'ghost'}
            disabled={!monolith.has_masks}
            aria-expanded={maskOpen}
            onClick={() => setMaskOpen((value) => !value)}
            className="flex-none"
          >
            Маска
          </Button>
        )}
        <ButtonLink
          href={href}
          compact
          variant="primary"
          aria-label={`Открыть ${name} в CAD`}
          transitionTypes={['nav-forward']}
          className="flex-none"
        >
          Открыть
        </ButtonLink>
      </div>

      {/* Щелчок по дорожке тоже раскрывает лист; с клавиатуры - кнопка шапки. */}
      <div onClick={toggle} className="px-[var(--s-2)]">
        <SheetPipelineStepper steps={steps} />
      </div>

      {(failedDetail || floor3dBadge) && (
        <div className="flex flex-wrap items-center gap-x-[var(--s-4)] gap-y-[var(--s-2)] px-[var(--s-2)]">
          {failedDetail && <p className="m-0 text-xs text-danger">{failedDetail}</p>}
          {floor3dBadge && (
            <StatusBadge tone={floor3dBadge.tone} dot={false}>
              {floor3dBadge.label}
            </StatusBadge>
          )}
        </div>
      )}

      {monolith && monolith.has_masks && maskOpen && (
        <CadMonolithMaskPreview
          key={`${revisionId}-${monolith.page_index}`}
          projectId={projectId}
          revisionId={revisionId}
          sheet={monolith}
          onClose={() => setMaskOpen(false)}
        />
      )}

      <div id={panelId}>
        {open && (
          <CadPipelineSheetControls
            projectId={projectId}
            revisionId={revisionId}
            sheet={sheet}
            position={position}
          />
        )}
      </div>
    </li>
  );
};
