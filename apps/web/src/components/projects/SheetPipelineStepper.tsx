import type { FC } from 'react';

import { cx } from '@/components/ui';
import {
  MAIN_STEP_KEYS,
  type IPipelineStep,
  type PipelineStepKey,
  type PipelineStepState,
} from '@/lib/cad/pipeline';
import { PIPELINE_STATE_WORDS } from '@/lib/cad/pipeline-view';

/** Шаг закончен: готов или не требуется. */
export const isFinished = (state: PipelineStepState): boolean =>
  state === 'done' || state === 'skipped';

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
  if (step.key === 'walls' && step.detail === 'контуры') {
    return {
      text: 'контуры',
      tone: step.state === 'done' ? 'success' : step.state === 'review' ? 'warning' : 'muted',
    };
  }
  return null;
};

/** Дорожка основных шагов листа на странице документа. */
export const SheetPipelineStepper: FC<{ readonly steps: readonly IPipelineStep[] }> = ({
  steps,
}) => {
  const track = steps.filter((step) =>
    (MAIN_STEP_KEYS as readonly PipelineStepKey[]).includes(step.key),
  );
  const current = track.find((step) => !isFinished(step.state)) ?? null;

  return (
    <div className="@container w-full cursor-pointer select-none">
      <ol className="m-0 grid list-none grid-cols-6 gap-0 p-0" aria-label="Шаги расчёта">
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
