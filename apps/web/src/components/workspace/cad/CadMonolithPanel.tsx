'use client';

import type { FC } from 'react';

import { Button, StatusBadge, type BadgeTone } from '@/components/ui';
import { MONOLITH_LAYERS } from '@/lib/cad/monolith-painter';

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

/** В просмотре доступна только настройка отображения, без действий со статусом. */
export const CadMonolithLayers: FC<IWorkspaceCadMonolith> = ({
  sheet,
  visible,
  onVisibleChange,
  layers,
  onToggleLayer,
  layerCounts,
  focusId,
  onFocusMask,
  onFitMask,
}) => {
  if (!sheet.has_masks && !sheet.has_axes && !sheet.has_plan_region) return null;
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

      {visible && focusId && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="text-muted [overflow-wrap:anywhere]">Выделен контур {focusId}</span>
          <Button
            compact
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
export const CadMonolithPanel: FC<IWorkspaceCadMonolith & { sheetLabel?: string | null }> = ({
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
  onNote,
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
}) => {
  const badge = statusBadgeOf(sheet.mask_status);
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
      </header>

      {sheet.qa_notes.length > 0 && (
        <div className="rounded-[var(--radius-sm)] border-l-2 border-warning bg-warning/10 p-[var(--s-4)]">
          <strong className="text-warning">Замечания ({sheet.qa_notes.length})</strong>
          <ul className="mt-[var(--s-2)] grid list-none gap-[var(--s-2)] p-0 [overflow-wrap:anywhere]">
            {sheet.qa_notes.map((note, index) => (
              <li key={index}>{note}</li>
            ))}
          </ul>
        </div>
      )}

      {sheet.has_masks && !visible && (
        <Button compact className="self-start" onClick={() => onVisibleChange(true)}>
          Показать маску КР
        </Button>
      )}
      {snapshot && visible && masks && masks.elements.length > 0 && (
        <div className="grid min-w-0 gap-[var(--s-3)]">
          <strong>Проверка контуров</strong>
          <MaskReviewQueue
            key={`${sheet.id}:${latestJob.job_id}`}
            masks={masks}
            focusId={focusId}
            onFocusMask={onFocusMask}
            onRelatedMask={onRelatedMask}
            onFitMask={onFitMask}
          />
          {onSourcePreview && (
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={!!sourcePreview}
                onChange={(event) => onSourcePreview(event.target.checked)}
              />
              Примерить контур по рёбрам PDF
            </label>
          )}
          {sourcePreview && (
            <p className="text-warning">
              Предпросмотр. Для правки доступна привязка к рёбрам PDF. Их номера попадут в
              замечание. Для приёмки вернитесь к исходной маске.
            </p>
          )}
        </div>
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

      {updateError && (
        <p className="m-0 text-micro text-danger" role="alert">
          Не удалось обновить статус: {updateError}
        </p>
      )}

      {sheet.has_masks && sheet.mask_status !== 'pending' && (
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
          {snapshot && visible && masks && onNote && (
            <details key={`${sheet.id}:${sheet.updated_at}:${focusId}`}>
              <summary className="min-h-8 cursor-pointer content-center font-medium text-accent">
                На доработку
              </summary>
              <form
                className="mt-[var(--s-2)] grid gap-[var(--s-3)]"
                onSubmit={(event) => {
                  event.preventDefault();
                  const text = new FormData(event.currentTarget).get('note')?.toString().trim();
                  if (text) onNote(text);
                }}
              >
                <label className="grid gap-[var(--s-2)]">
                  {focusId ? `Замечание к маске ${focusId}` : 'Замечание к листу'}
                  <textarea
                    name="note"
                    rows={3}
                    className="min-w-0 resize-y rounded border border-border bg-surface p-[var(--s-3)] text-text"
                    required
                    maxLength={400}
                  />
                </label>
                <Button
                  compact
                  type="submit"
                  className="justify-self-start"
                  disabled={updating || jobActive}
                >
                  Отправить замечание
                </Button>
              </form>
            </details>
          )}
        </div>
      )}

      {!snapshot && (onRefineWithAi || onRecomputeSheet) && (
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

      {jobActive && (
        <div className="flex items-center gap-[var(--s-1)]" role="status">
          <StatusBadge tone="accent">{activeJobLabel}</StatusBadge>
        </div>
      )}

      {launchError && (
        <p className="m-0 text-micro text-danger" role="alert">
          Не удалось запустить обработку: {launchError}
        </p>
      )}

      {failedJobMessage && (
        <p className="m-0 text-micro text-danger" role="alert">
          Ошибка обработки: {failedJobMessage}
        </p>
      )}
    </section>
  );
};
