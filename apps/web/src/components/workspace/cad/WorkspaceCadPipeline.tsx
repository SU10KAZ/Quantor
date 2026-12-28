'use client';

import type { CadPipelineSheetRead } from '@quantor/api-client';
import type { FC } from 'react';

import { Button, Skeleton } from '@/components/ui';
import { formatFloorTitle, formatFloorTitleFull } from '@/lib/cad/floor-title';
import {
  isUpdateActive,
  qualityWord,
  sheetStaleHint,
  sheetStaleTexts,
  sheetUpdateNote,
  type IPipelineStep,
  type PipelineStepKey,
} from '@/lib/cad/pipeline';
import {
  PIPELINE_STATE_GLYPHS,
  PIPELINE_STATE_TONES,
  PIPELINE_STATE_WORDS,
} from '@/lib/cad/pipeline-view';
import { queuePositionText } from '@/lib/cad/queue-view';

import type { IWorkspaceCadConvert } from './types';
import type { IWorkspaceCad } from './useWorkspaceCad';
import type { IWorkspaceCadPipeline } from './useWorkspaceCadPipeline';
import { WorkspaceCadConvert } from './WorkspaceCadConvert';
import { WorkspaceCadWallsRetry } from './WorkspaceCadWallsRetry';

/** Разделы правой панели, в которые ведут действия шагов. */
export const PIPELINE_PANEL_CONSTRUCTIONS = 'constructions';
export const PIPELINE_PANEL_MEP = 'mep';

/**
 * Доступные переходы из обработки листа, включая инструменты документа без готового DXF.
 */
export const openablePanels = ({ side, left }: Pick<IWorkspaceCad, 'side' | 'left'>): string[] => [
  ...(side.view?.mep ? [PIPELINE_PANEL_MEP] : []),
  ...(side.view && side.constructions ? [PIPELINE_PANEL_CONSTRUCTIONS] : []),
  ...(side.style ? ['style'] : []),
  ...(left ? ['jobs'] : []),
];

export interface IWorkspaceCadPipelineProps {
  readonly pipeline: IWorkspaceCadPipeline;
  /** Запуск преобразования листа (единственное место запуска); `null` - лист не выбран. */
  readonly convert: IWorkspaceCadConvert | null;
  /** Разделы панели, которые сейчас есть: действие в отсутствующий раздел не показывается. */
  readonly openablePanels: readonly string[];
  readonly onOpenPanel: (id: string) => void;
  /** Роль может запускать обработку; `false` - только шаги и переходы. */
  readonly canEdit?: boolean;
}

const TONE_TEXT: Readonly<Record<string, string>> = {
  neutral: 'text-muted',
  accent: 'text-accent',
  success: 'text-success',
  warning: 'text-warning',
  danger: 'text-danger',
};

const HINT =
  'Конструкции и зоны считаются сами вслед за контурами чертежа. Зоны и трассы — предложения расчёта: проверьте их и примите лист.';

const ACTIONABLE = new Set(['todo', 'failed', 'review']);

/** Первый шаг, ждущий действия: по нему показывается единственное основное действие. */
const nextStep = (steps: readonly IPipelineStep[]): IPipelineStep | null =>
  steps.find((step) => ACTIONABLE.has(step.state)) ?? null;

const BUTTON = 'self-start max-md:h-[44px]';

/** Виды листа с DXF, у которых последнее задание расчёта конструкций упало. */
const failedWallsViews = (sheet: CadPipelineSheetRead | null): number[] =>
  (sheet?.views ?? [])
    .filter((view) => {
      const walls = view.walls;
      if (!view.has_dxf || walls === null) return false;
      if (walls.status === 'queued' || walls.status === 'running') return false;
      return walls.status !== 'succeeded' || walls.result_status === 'failed';
    })
    .map((view) => view.view);

/**
 * Содержимое окна «Обработка листа» у бейджа в шапке: шаги расчёта открытого листа и одно
 * следующее действие. Запуск преобразования и калибровка живут только здесь (`WorkspaceCadConvert`).
 */
export const WorkspaceCadPipeline: FC<IWorkspaceCadPipelineProps> = ({
  pipeline,
  convert,
  openablePanels,
  onOpenPanel,
  canEdit = true,
}) => {
  const {
    steps,
    sheet,
    isPending,
    isError,
    refetch,
    startAutoZones,
    startingZones,
    zonesError,
    queueAhead,
  } = pipeline;
  const convertNode = convert ? (
    <WorkspaceCadConvert key={convert.pageIndex} {...convert} canEdit={canEdit} />
  ) : null;

  if (isPending) {
    return (
      <div
        role="status"
        aria-label="Загрузка обработки листа"
        className="flex flex-col gap-[var(--s-3)]"
      >
        <Skeleton className="h-[20px] w-[60%]" />
        <Skeleton className="h-[16px] w-[80%]" />
        <Skeleton className="h-[16px] w-[70%]" />
      </div>
    );
  }

  if (isError) {
    return (
      <div className="flex flex-col gap-[var(--s-4)]" data-testid="workspace-cad-pipeline">
        <p role="alert" className="text-xs text-danger">
          Не удалось загрузить состояние обработки листа.
        </p>
        <Button compact onClick={refetch} className={BUTTON}>
          Повторить
        </Button>
        {convertNode}
      </div>
    );
  }

  const next = nextStep(steps);
  const canOpen = (id: string) => openablePanels.includes(id);

  const action = (key: PipelineStepKey, state: IPipelineStep['state']) => {
    // Лист уже преобразован: повторный запуск (после обновления правил расчёта) - вторичное действие.
    // Пока новый расчёт идёт, второй не предлагается.
    if (key === 'convert' && state === 'done' && next?.key !== 'convert' && convert) {
      if (!canEdit || (sheet && isUpdateActive(sheet))) return null;
      return (
        <WorkspaceCadConvert
          key={convert.pageIndex}
          {...convert}
          canEdit={canEdit}
          again
          currentJobId={sheet?.convert?.job_id ?? null}
        />
      );
    }
    if (next?.key !== key) return null;
    if (key === 'calibration' || key === 'convert') return convertNode;
    if (key === 'walls' && state === 'failed') {
      const jobId = sheet?.convert?.job_id;
      const failedViews = failedWallsViews(sheet);
      const showRetry =
        canEdit && convert !== null && jobId !== undefined && failedViews.length > 0;
      if (!showRetry && !canOpen(PIPELINE_PANEL_CONSTRUCTIONS)) return null;
      return (
        <div className="flex min-w-0 flex-col items-start gap-[var(--s-3)]">
          {showRetry && (
            <WorkspaceCadWallsRetry
              key={`${jobId}:${failedViews.join(',')}`}
              projectId={convert.projectId}
              revisionId={convert.revisionId}
              jobId={jobId}
              pageIndex={convert.pageIndex}
              views={failedViews}
            />
          )}
          {canOpen(PIPELINE_PANEL_CONSTRUCTIONS) && (
            <Button
              compact
              onClick={() => onOpenPanel(PIPELINE_PANEL_CONSTRUCTIONS)}
              className={BUTTON}
            >
              Открыть Конструкции
            </Button>
          )}
        </div>
      );
    }
    const view = sheet?.views.find((row) => row.has_dxf);
    if (
      canEdit &&
      key === 'zones' &&
      (state === 'failed' || (state === 'todo' && (view?.zones_count ?? 0) === 0))
    ) {
      return (
        <div className="flex flex-col gap-[var(--s-2)]">
          <Button
            variant="primary"
            compact
            loading={startingZones}
            onClick={() => void startAutoZones()}
            className={BUTTON}
          >
            Разметить зоны автоматически
          </Button>
          {zonesError && (
            <p role="alert" className="text-xs text-danger [overflow-wrap:anywhere]">
              {zonesError}
            </p>
          )}
        </div>
      );
    }
    if (key === 'approval' && state === 'review' && canOpen(PIPELINE_PANEL_MEP)) {
      return (
        <Button
          variant="primary"
          compact
          onClick={() => onOpenPanel(PIPELINE_PANEL_MEP)}
          className={BUTTON}
        >
          Перейти к приёмке
        </Button>
      );
    }
    if (key === 'routes' && state === 'review' && canOpen(PIPELINE_PANEL_MEP)) {
      return (
        <Button
          variant="primary"
          compact
          onClick={() => onOpenPanel(PIPELINE_PANEL_MEP)}
          className={BUTTON}
        >
          Проверить трассы
        </Button>
      );
    }
    return null;
  };

  const floorTitle = formatFloorTitle(sheet?.floor_title, '');
  // Новый расчёт поверх готового листа: шаг остаётся «готово» по прежнему результату.
  const update = sheet ? sheetUpdateNote(sheet) : null;
  const staleHint = sheet ? sheetStaleHint(sheet) : null;

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-5)]" data-testid="workspace-cad-pipeline">
      {floorTitle !== '' && (
        <p
          data-testid="pipeline-floor-title"
          title={formatFloorTitleFull(sheet?.floor_title) ?? undefined}
          className="m-0 text-sm font-semibold [overflow-wrap:anywhere]"
        >
          {floorTitle}
          <span className="ml-[var(--s-3)] text-xs font-normal text-muted">
            Лист {sheet?.page_label ?? (sheet ? sheet.page_index + 1 : '')}
          </span>
        </p>
      )}
      <ol
        className="m-0 flex list-none flex-col gap-[var(--s-4)] p-0"
        aria-label="Шаги обработки листа"
      >
        {steps.map((step) => {
          // Порог качества: у готового шага с замечаниями - слово `qualityWord` и причины.
          const review = step.review ?? [];
          const tone =
            review.length > 0
              ? 'text-warning'
              : (TONE_TEXT[PIPELINE_STATE_TONES[step.state]] ?? 'text-muted');
          const extra = action(step.key, step.state);
          const position =
            step.state === 'queued' && step.jobId !== null
              ? queuePositionText(queueAhead.get(step.jobId))
              : null;
          return (
            <li key={step.key} className="flex min-w-0 flex-col gap-[var(--s-2)]">
              <div className="flex min-w-0 flex-wrap items-baseline gap-x-[var(--s-3)]">
                <span aria-hidden="true" className={`w-[1.25em] flex-none text-center ${tone}`}>
                  {review.length > 0
                    ? PIPELINE_STATE_GLYPHS.review
                    : PIPELINE_STATE_GLYPHS[step.state]}
                </span>
                <span className="text-sm font-medium">{step.label}</span>
                <span className={`text-xs ${tone}`}>
                  {review.length > 0 ? qualityWord(sheet?.state) : PIPELINE_STATE_WORDS[step.state]}
                </span>
              </div>
              {review.length > 0 && (
                <ul
                  data-testid="pipeline-quality-reasons"
                  className="m-0 list-disc pl-[calc(1.25em+var(--s-3)+var(--s-5))] text-xs text-warning [overflow-wrap:anywhere]"
                >
                  {review.map((reason) => (
                    <li key={reason}>{reason}</li>
                  ))}
                </ul>
              )}
              {step.key === 'convert' && update && (
                <p
                  role="status"
                  data-testid="pipeline-convert-update"
                  className={`m-0 pl-[calc(1.25em+var(--s-3))] text-xs [overflow-wrap:anywhere] ${TONE_TEXT[update.tone]}`}
                >
                  {update.text}
                </p>
              )}
              {position && (
                <p
                  data-testid="pipeline-queue-position"
                  className="m-0 pl-[calc(1.25em+var(--s-3))] text-xs text-muted"
                >
                  {position}
                </p>
              )}
              {step.detail && (
                <p
                  className={`m-0 pl-[calc(1.25em+var(--s-3))] text-xs [overflow-wrap:anywhere] ${
                    step.state === 'failed' ? 'text-danger' : 'text-muted'
                  }`}
                >
                  {step.detail}
                </p>
              )}
              {extra && <div className="pl-[calc(1.25em+var(--s-3))]">{extra}</div>}
            </li>
          );
        })}
      </ol>
      {sheet && staleHint && (
        <p
          role="status"
          data-testid="pipeline-stale"
          title={sheetStaleTexts(sheet).join('; ')}
          className="m-0 text-xs text-muted [overflow-wrap:anywhere]"
        >
          {staleHint}
        </p>
      )}
      <p className="text-xs text-muted">{HINT}</p>
      {(canOpen('style') || canOpen('jobs')) && (
        <details className="border-t border-border pt-[var(--s-3)] text-xs">
          <summary className="min-h-8 cursor-pointer max-lg:min-h-[44px] content-center font-medium text-muted">
            Инструменты документа
          </summary>
          <div className="flex flex-wrap gap-[var(--s-3)] pt-[var(--s-2)]">
            {canOpen('style') && (
              <Button compact onClick={() => onOpenPanel('style')} className={BUTTON}>
                Профиль оформления
              </Button>
            )}
            {canOpen('jobs') && (
              <Button compact onClick={() => onOpenPanel('jobs')} className={BUTTON}>
                Задания документа
              </Button>
            )}
          </div>
        </details>
      )}
    </div>
  );
};
