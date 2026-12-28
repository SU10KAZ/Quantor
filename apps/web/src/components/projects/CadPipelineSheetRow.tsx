import type { CadMonolithSheetRead, CadPipelineSheetRead } from '@quantor/api-client';
import { useId, useState, type FC } from 'react';

import { SectionMark } from '@/components/cad/SectionMark';
import { SheetStatusBadge } from '@/components/cad/SheetStatusBadge';
import { type BadgeTone, Button, ButtonLink, cx, StatusBadge } from '@/components/ui';
import { IconChevronRight } from '@/components/ui/icons';
import { formatFloorTitle, formatFloorTitleFull } from '@/lib/cad/floor-title';
import { monolithCompactSummary } from '@/lib/cad/monolith-summary';
import {
  isAutoScaleUnconfirmed,
  MAIN_STEP_KEYS,
  MAIN_STEP_TOTAL,
  PIPELINE_STEP_LABELS,
  sheetProgress,
  sheetQualityNote,
  sheetStaleHint,
  sheetStaleTexts,
  sheetSteps,
  sheetSummary,
  sheetUpdateNote,
  type IPipelineStep,
  type PipelineStepKey,
  type PipelineStepState,
} from '@/lib/cad/pipeline';
import {
  isStateByMask,
  isVolumeOnly,
  mergedSheetState,
  VOLUME_ONLY_HINT,
  type SheetState,
} from '@/lib/cad/sheet-state';
import { workspaceCadHref } from '@/lib/cad/workspace-url';
import type { SectionId } from '@/lib/documentSections';
import { sheetStatusOf } from '@/lib/sheet-status';

import { CadMonolithMaskPreview } from './CadMonolithSection';
import { CadPipelineSheetControls } from './CadPipelineSheetControls';
import { isFinished, SheetPipelineStepper } from './SheetPipelineStepper';

/**
 * Лист в панели «Обработка»: состояние одним словом, под дорожкой шагов - подробности к нему, и
 * переход к листу. Нажатие на шапку раскрывает управление шагами (запуск, повтор, причина отказа).
 * Необязательный 3D DXF в дорожку не входит и показан отдельной меткой. Слева -
 * чекбокс выбора для массового запуска: отдельная тап-цель, строку не раскрывает.
 */

export interface ICadPipelineSheetRowProps {
  readonly projectId: string;
  readonly revisionId: string;
  readonly sheet: CadPipelineSheetRead;
  /** Контуры конструкций КР (монолит) на листе, если есть. */
  readonly monolith?: CadMonolithSheetRead | null;
  /** Задание тома КР в очереди или идёт. */
  readonly volumeRunning?: boolean;
  /** Раздел документа; `null` - не определился, пометки нет. */
  readonly section?: SectionId | null;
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
): IMetaIndicator =>
  sheet.convert?.status === 'succeeded' || monolith?.has_masks
    ? { label: 'Отрисован', tone: 'success' }
    : { label: 'Не отрисован', tone: 'neutral' };

const FLOOR3D_BADGES: Partial<Record<PipelineStepState, { tone: BadgeTone; label: string }>> = {
  queued: { tone: 'accent', label: '3D DXF: в очереди' },
  running: { tone: 'accent', label: '3D DXF…' },
  done: { tone: 'success', label: '3D DXF готов' },
  failed: { tone: 'danger', label: '3D DXF: ошибка' },
};

/** Контуры есть - они построены, ждут только человека; иначе шаг говорит состояние листа. */
const monolithWallsState = (state: SheetState, hasMasks: boolean): PipelineStepState => {
  if (hasMasks) return 'done';
  return state === 'failed' || state === 'running' ? state : 'todo';
};

const monolithSteps = (monolith: CadMonolithSheetRead, state: SheetState): IPipelineStep[] => {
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
    step('walls', monolithWallsState(state, monolith.has_masks), 'контуры'),
    step('zones', 'skipped'),
    step('approval', state === 'done' || state === 'review' ? state : 'todo'),
    step('routes', 'skipped'),
  ];
};

export const CadPipelineSheetRow: FC<ICadPipelineSheetRowProps> = ({
  projectId,
  revisionId,
  sheet,
  monolith = null,
  volumeRunning = false,
  section = null,
  position,
  selected,
  selectable,
  onSelectedChange,
}) => {
  const [open, setOpen] = useState(false);
  const [maskOpen, setMaskOpen] = useState(false);
  const panelId = useId();
  const state = mergedSheetState(sheet.state, monolith, volumeRunning);
  // Шаги - по строке КР, если состояние решила она или лист ещё не считали.
  const byMask =
    isStateByMask(sheet.state, monolith, volumeRunning) ||
    (sheet.state === 'idle' && sheet.convert === null);
  const maskRow = byMask ? monolith : null;
  const steps = maskRow ? monolithSteps(maskRow, state) : sheetSteps(sheet);
  const status = sheetStatusOf(state);
  const detail = maskRow ? null : sheetSummary(sheet).detail;
  const progress = maskRow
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
  const update = sheetUpdateNote(sheet);
  const quality = sheetQualityNote({ ...sheet, state });
  const staleHint = sheetStaleHint(sheet);
  const failed = steps.find((step) => step.state === 'failed' && step.key !== 'floor3d');
  const failedDetail = maskRow ? null : (failed?.detail ?? null);
  const floor3d = steps.find((step) => step.key === 'floor3d');
  const floor3dBadge = floor3d ? FLOOR3D_BADGES[floor3d.state] : undefined;
  const sheetName = `Лист ${sheet.page_label ?? sheet.page_index + 1}`;
  // Главное - этаж по заголовку плана или наименование листа; номер листа - серой подписью ниже.
  const floorTitle = formatFloorTitle(sheet.floor_title, '');
  const title = sheet.title || monolith?.title;
  const name = floorTitle || title || sheetName;
  const subtitle =
    name === sheetName ? null : [sheetName, floorTitle && title].filter(Boolean).join(' · ');

  const toggle = () => setOpen((value) => !value);

  const href = workspaceCadHref(projectId, {
    revision: revisionId,
    position,
    // Лист с контурами КР открывается так же, как из списка листов: 3D - по контурам.
    job: monolith?.has_masks ? null : (sheet.convert?.job_id ?? null),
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
      {/* Ниже `md` действия - второй строкой: рядом с ними названию остаётся по 2-3 буквы. */}
      <div className="flex flex-wrap items-center gap-[var(--s-3)] md:flex-nowrap">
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
          className="group flex min-h-[44px] min-w-0 flex-1 basis-[calc(100%-44px-var(--s-3))] items-center gap-[var(--s-3)] text-left md:basis-0"
        >
          <IconChevronRight
            className={cx(
              'flex-none text-muted transition-transform duration-150 group-hover:text-text motion-reduce:transition-none',
              open && 'rotate-90 text-text',
            )}
          />
          {/* Слева - этаж и лист, справа ровной колонкой - состояние: строки читаются сверху вниз. */}
          <span className="flex min-w-0 flex-1 flex-col gap-[var(--s-2)] md:flex-row md:items-center md:gap-[var(--s-4)]">
            <span className="flex min-w-0 flex-col md:flex-1">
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
                <SectionMark section={section} />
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
            <span className="flex flex-none flex-wrap items-center gap-[var(--s-2)] md:max-w-[55%] md:justify-end">
              <span title={detail ?? undefined}>
                <SheetStatusBadge status={status} />
              </span>
              <span
                className="font-mono text-xs text-muted tabular"
                title="Завершено основных шагов"
              >
                {`${progress.done} из ${progress.total}`}
              </span>
            </span>
          </span>
        </button>
        <div className="flex flex-none justify-end gap-[var(--s-3)] max-md:w-full">
          {monolith && (
            <Button
              type="button"
              compact
              variant={maskOpen ? 'default' : 'ghost'}
              disabled={!monolith.has_masks}
              aria-expanded={maskOpen}
              onClick={() => setMaskOpen((value) => !value)}
              className="flex-none max-md:h-[44px]"
            >
              Контуры
            </Button>
          )}
          <ButtonLink
            href={href}
            compact
            variant="default"
            aria-label={`Открыть ${name}`}
            transitionTypes={['nav-forward']}
            className="flex-none max-md:h-[44px]"
          >
            Открыть
          </ButtonLink>
        </div>
      </div>

      {/* Щелчок по дорожке тоже раскрывает лист; с клавиатуры - кнопка шапки. */}
      <div onClick={toggle} className="px-[var(--s-2)]">
        <SheetPipelineStepper steps={steps} />
      </div>

      {/* Состояние - одно слово в шапке; этап, причина и что сделать - здесь. */}
      {(detail || failedDetail || update || quality || staleHint || floor3dBadge) && (
        <div className="flex flex-col items-start gap-[var(--s-2)] px-[var(--s-2)] text-xs [overflow-wrap:anywhere]">
          {detail && (
            <p className={cx('m-0', state === 'failed' ? 'text-danger' : 'text-muted')}>{detail}</p>
          )}
          {failedDetail && <p className="m-0 text-danger">{failedDetail}</p>}
          {update && (
            <p className={cx('m-0', update.tone === 'danger' ? 'text-danger' : 'text-accent')}>
              {update.text}
            </p>
          )}
          {quality && (
            <p className="m-0 text-warning first-letter:uppercase">
              {`${quality.label}: ${quality.reasons.join('; ')}`}
            </p>
          )}
          {staleHint && (
            <p title={sheetStaleTexts(sheet).join('; ')} className="m-0 text-muted">
              {staleHint}
            </p>
          )}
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
        {open &&
          (isVolumeOnly(sheet, monolith) ? (
            <p className="m-0 px-[var(--s-2)] text-sm text-muted">{VOLUME_ONLY_HINT}</p>
          ) : (
            <CadPipelineSheetControls
              projectId={projectId}
              revisionId={revisionId}
              sheet={sheet}
              position={position}
            />
          ))}
      </div>
    </li>
  );
};
