'use client';

import { useMemo, type FC } from 'react';

import { MonolithLaunch } from '@/components/cad/MonolithLaunch';
import { Button, StatusBadge, type BadgeTone } from '@/components/ui';
import { reviewSteps } from '@/lib/cad/manual-mask-review';
import { maskLayer, MONOLITH_LAYERS } from '@/lib/cad/monolith-painter';

import { ORIGINAL_STROKE, PREVIEW_STROKE } from './mask-comparison';
import { MaskAcceptance } from './MaskAcceptance';
import { MaskDepthReview } from './MaskDepthReview';
import { MaskReviewQueue } from './MaskReviewQueue';
import type { IWorkspaceCadMonolith } from './types';

const statusBadgeOf = (status: string): { readonly label: string; readonly tone: BadgeTone } => {
  switch (status) {
    case 'ready':
      return { label: 'Маска готова', tone: 'accent' };
    case 'needs_review':
      return { label: 'На проверке', tone: 'warning' };
    case 'approved':
      return { label: 'Принято', tone: 'success' };
    case 'failed':
      return { label: 'Ошибка', tone: 'danger' };
    case 'pending':
      return { label: 'В очереди', tone: 'neutral' };
    default:
      return { label: status, tone: 'neutral' };
  }
};

/** Есть ли что показывать в блоке слоёв листа. */
export const hasMonolithLayers = (sheet: IWorkspaceCadMonolith['sheet']): boolean =>
  sheet.has_masks || !!sheet.has_axes || !!sheet.has_plan_region;

/** Версия контуров этого листа и построение всего тома. */
const SheetMasksOrigin: FC<
  Pick<IWorkspaceCadMonolith, 'launch' | 'sheet' | 'masks'> & { canEdit: boolean }
> = ({ launch, sheet, masks, canEdit }) =>
  launch ? (
    <MonolithLaunch
      {...launch}
      canEdit={canEdit}
      sheetVersion={
        !sheet.has_masks
          ? undefined
          : masks
            ? { built: masks.generator_version, builtAt: masks.masks_built_at }
            : null
      }
    />
  ) : null;

/** В просмотре доступна только настройка отображения, без действий со статусом. */
export const CadMonolithLayers: FC<IWorkspaceCadMonolith & { canEdit?: boolean }> = ({
  canEdit = true,
  sheet,
  visible,
  onVisibleChange,
  layers,
  onToggleLayer,
  layerCounts,
  focusId,
  onFocusMask,
  onFitMask,
  review,
  sourcePreview,
  launch,
  masks,
}) => {
  if (!hasMonolithLayers(sheet)) return null;
  const draft = review?.drawing || !!review?.draft;
  const shownLayers = MONOLITH_LAYERS.filter(({ key }) => layerCounts[key] > 0);
  return (
    <section
      aria-label="Слои маски КР"
      className="flex flex-col gap-[var(--s-3)] border-b border-border pb-[var(--s-4)]"
    >
      <div className="flex flex-wrap items-center justify-between gap-[var(--s-2)]">
        <label className="inline-flex cursor-pointer items-center gap-[var(--s-2)] text-xs font-semibold text-text select-none">
          <input
            type="checkbox"
            checked={visible}
            disabled={draft && sourcePreview}
            onChange={(event) => onVisibleChange(event.target.checked)}
            className="accent-accent"
          />
          <span>Маска КР</span>
        </label>
        <div className="flex flex-wrap items-center gap-[var(--s-1)]">
          {sheet.scale_confirmed && (
            <StatusBadge tone="success" dot={false}>
              Масштаб ✓
            </StatusBadge>
          )}
          {sheet.has_axes && (
            <StatusBadge tone="accent" dot={false}>
              Оси ✓
            </StatusBadge>
          )}
        </div>
      </div>
      <SheetMasksOrigin launch={launch} sheet={sheet} masks={masks} canEdit={canEdit} />

      {visible && focusId && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="text-muted [overflow-wrap:anywhere]">Выделен контур {focusId}</span>
          <Button
            compact
            disabled={draft}
            onClick={() => {
              onFocusMask?.('');
              onFitMask?.('');
            }}
          >
            Весь лист
          </Button>
        </div>
      )}
      {visible && shownLayers.length > 0 && (
        <div className="grid grid-cols-[repeat(auto-fit,minmax(min(150px,100%),1fr))] gap-x-[var(--s-3)]">
          {shownLayers.map(({ key, label, swatch }) => (
            <label
              key={key}
              className="flex min-h-8 cursor-pointer items-center gap-[var(--s-2)] text-xs text-text select-none max-md:min-h-[44px]"
            >
              <input
                type="checkbox"
                checked={layers[key]}
                disabled={draft}
                onChange={() => onToggleLayer(key)}
                className="accent-accent"
              />
              <span
                aria-hidden="true"
                className="size-[9px] shrink-0 rounded-[2px]"
                style={{ backgroundColor: swatch }}
              />
              <span>
                {label} ({layerCounts[key]})
              </span>
            </label>
          ))}
        </div>
      )}
    </section>
  );
};

/** Проверка: замечания, обход контуров и решение по листу. */
export const CadMonolithPanel: FC<
  IWorkspaceCadMonolith & { sheetLabel?: string | null; canEdit?: boolean }
> = (props) => {
  const {
    canEdit = true,
    review,
    launch,
    sheet,
    sheetLabel,
    visible,
    onVisibleChange,
    masks,
    focusId,
    onFocusMask,
    onRelatedMask,
    sourcePreview,
    onSourcePreview,
    onFitMask,
    masksLoading,
    masksError,
    updating,
    updateError,
    onSetStatus,
    jobActive = false,
    latestJob = null,
    launching = false,
    launchError = null,
    onRefineWithAi,
    onRecomputeSheet,
  } = props;
  const badge = statusBadgeOf(sheet.mask_status);
  const step = review?.step == null ? undefined : reviewSteps[review.step];
  const queueMasks = useMemo(
    () =>
      !masks || !step
        ? masks
        : {
            ...masks,
            elements: masks.elements.filter((el) => step.layers.includes(maskLayer(el))),
          },
    [masks, step],
  );
  const snapshot =
    latestJob?.stage_mode === 'mask_snapshot' || latestJob?.stage_mode === 'auto_masks';
  const latestJobForSheet =
    latestJob !== null &&
    (latestJob.page_indexes === null || latestJob.page_indexes.includes(sheet.page_index));
  const failedJobMessage =
    !jobActive && latestJobForSheet && latestJob.status === 'failed'
      ? (latestJob.error_message ?? latestJob.error_code ?? 'Задание завершилось с ошибкой')
      : null;
  const activeJobLabel = latestJob?.status === 'queued' ? 'В очереди…' : 'Идёт обработка листа…';

  return (
    <section
      aria-label="Проверка маски КР"
      className="flex min-w-0 flex-col gap-[var(--s-5)] text-xs"
    >
      <header className="flex flex-col gap-[var(--s-2)]">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <strong className="text-sm [overflow-wrap:anywhere]">
            {sheetLabel ? `Лист ${sheetLabel} · ` : ''}Маска КР
          </strong>
          <StatusBadge tone={badge.tone}>{badge.label}</StatusBadge>
        </div>
        {sheet.title && <p className="text-muted [overflow-wrap:anywhere]">{sheet.title}</p>}
        <SheetMasksOrigin launch={launch} sheet={sheet} masks={masks} canEdit={canEdit} />
      </header>
      {review && (
        <MaskAcceptance
          key={`${sheet.id}:${sheet.updated_at}`}
          {...props}
          review={review}
          canEdit={canEdit}
        />
      )}

      {!review &&
        sheet.qa_notes.map((note, index) => (
          <p key={index} className="text-warning [overflow-wrap:anywhere]">
            {note}
          </p>
        ))}

      {updateError && !review?.draft && (
        <p className="m-0 text-micro text-danger" role="alert">
          Не удалось сохранить: {updateError}
        </p>
      )}

      {sheet.has_masks && !visible && review?.step == null && (
        <Button compact className="self-start" onClick={() => onVisibleChange(true)}>
          Показать маску КР
        </Button>
      )}
      {snapshot &&
      visible &&
      masks?.depth_groups?.length &&
      props.onFitDepth &&
      (review?.step == null || step?.layers.includes('depth_label')) &&
      review?.snapshotId &&
      !masksError &&
      !jobActive &&
      !updating &&
      !sourcePreview &&
      !review?.drawing &&
      !review?.draft ? (
        <MaskDepthReview
          key={`${sheet.id}:${sheet.updated_at}:${review?.step}`}
          groups={masks.depth_groups}
          selected={props.depthIndex}
          conflict={masks.depth_conflict}
          locate={props.onFitDepth}
        />
      ) : null}
      {snapshot && visible && queueMasks && queueMasks.elements.length > 0 && (
        <fieldset
          disabled={review?.drawing || !!review?.draft}
          className="grid min-w-0 gap-[var(--s-3)] disabled:opacity-60"
        >
          <strong>Проверка контуров</strong>
          <MaskReviewQueue
            key={`${sheet.id}:${latestJob.job_id}:${review?.step}`}
            masks={queueMasks}
            focusId={focusId}
            onFocusMask={onFocusMask}
            onRelatedMask={onRelatedMask}
            onFitMask={onFitMask}
          />
          {onSourcePreview && (
            <div className="grid min-w-0 gap-2 rounded border border-border bg-surface p-2">
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={!!sourcePreview}
                  onChange={(event) => onSourcePreview(event.target.checked)}
                />
                Примерить контур по рёбрам PDF
              </label>
              {sourcePreview && (
                <>
                  <div className="grid gap-1" aria-live="polite">
                    <span className="flex items-center gap-2">
                      <span
                        aria-hidden="true"
                        className="w-7 border-t-2 border-dashed"
                        style={{ borderColor: ORIGINAL_STROKE }}
                      />
                      Исходная маска · пунктир
                    </span>
                    <span className="flex items-center gap-2">
                      <span
                        aria-hidden="true"
                        className="w-7 border-t-2"
                        style={{ borderColor: PREVIEW_STROKE }}
                      />
                      По рёбрам PDF · сплошная
                    </span>
                  </div>
                  <p className="text-muted">
                    Примерка не сохранена. Привязка доступна по рёбрам PDF.
                    {review?.drawing || review?.draft
                      ? ' Сначала завершите или отмените замечание.'
                      : ' Для приёмки вернитесь к исходной маске.'}
                  </p>
                  <Button compact onClick={() => onSourcePreview(false)}>
                    Вернуть исходный контур
                  </Button>
                </>
              )}
            </div>
          )}
        </fieldset>
      )}
      {masksLoading && (
        <p className="m-0 text-micro text-muted" role="status">
          Загрузка маски…
        </p>
      )}

      {masksError && (
        <p className="m-0 text-micro text-danger" role="alert">
          Не удалось загрузить маску: {masksError}
        </p>
      )}

      {canEdit && !review && sheet.has_masks && sheet.mask_status !== 'pending' && (
        <div className="flex flex-col gap-[var(--s-3)] border-t border-border pt-[var(--s-4)]">
          <div className="flex flex-wrap gap-[var(--s-3)]">
            {sheet.mask_status !== 'approved' && sheet.mask_status !== 'failed' && (
              <Button
                variant="primary"
                disabled={updating || sourcePreview}
                onClick={() => onSetStatus('approved')}
              >
                {snapshot ? 'Принять весь лист' : 'Принять маску'}
              </Button>
            )}
            {sheet.mask_status !== 'needs_review' && (
              <Button disabled={updating} onClick={() => onSetStatus('needs_review')}>
                {sheet.mask_status === 'approved' ? 'Вернуть на проверку' : 'На проверку'}
              </Button>
            )}
          </div>
        </div>
      )}

      {canEdit && !snapshot && (onRefineWithAi || onRecomputeSheet) && (
        <div className="flex flex-wrap items-center gap-[var(--s-2)]">
          {onRefineWithAi && (
            <Button
              type="button"
              variant="default"
              compact
              disabled={jobActive || launching}
              onClick={onRefineWithAi}
              className="border-accent/50 text-accent hover:bg-accent/10"
            >
              Доработать (ИИ)
            </Button>
          )}
          {onRecomputeSheet && (
            <Button
              type="button"
              variant="ghost"
              compact
              disabled={jobActive || launching}
              onClick={onRecomputeSheet}
            >
              Пересчитать
            </Button>
          )}
        </div>
      )}

      {jobActive && !launch && (
        <div className="flex items-center gap-[var(--s-1)]" role="status">
          <StatusBadge tone="accent">{activeJobLabel}</StatusBadge>
        </div>
      )}

      {launchError && (
        <p className="m-0 text-micro text-danger" role="alert">
          Не удалось запустить обработку: {launchError}
        </p>
      )}

      {failedJobMessage && !launch && (
        <p className="m-0 text-micro text-danger" role="alert">
          Ошибка обработки: {failedJobMessage}
        </p>
      )}
    </section>
  );
};
