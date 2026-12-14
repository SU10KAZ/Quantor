'use client';

import type { FC } from 'react';

import { Button, StatusBadge, type BadgeTone } from '@/components/ui';
import { MONOLITH_LAYERS, type MonolithLayerKey } from '@/lib/cad/monolith-painter';

import type { IWorkspaceCadMonolith } from './types';

const LAYER_ORDER: readonly MonolithLayerKey[] = [
  'axes',
  'plan_roi',
  'slab',
  'slab_hole',
  'column',
  'wall',
  'vertical',
  'zone',
  'capital',
  'review',
  'unresolved_zone',
  'depth_label',
  'other',
];

const LAYER_STYLE_BY_KEY = Object.fromEntries(
  MONOLITH_LAYERS.map((layer) => [layer.key, layer]),
) as Readonly<Record<MonolithLayerKey, (typeof MONOLITH_LAYERS)[number]>>;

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

/**
 * Компактный блок управления полистовой маской монолита КР текущего листа в боковой панели CAD:
 * переключатель «Маска КР», слои, статус проверки, замечания QA и кнопки принятия / на проверку.
 */
export const CadMonolithPanel: FC<IWorkspaceCadMonolith> = ({
  sheet,
  visible,
  onVisibleChange,
  layers,
  onToggleLayer,
  layerCounts,
  masks,
  focusId,
  onFocusMask,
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
  const snapshot = latestJob?.stage_mode === 'mask_snapshot';
  const canShowOverlay =
    sheet.has_masks || Boolean(sheet.has_axes) || Boolean(sheet.has_plan_region);
  const shownLayerKeys = LAYER_ORDER.filter((key) => {
    if (
      snapshot ||
      ['zone', 'vertical', 'capital', 'review', 'unresolved_zone', 'depth_label'].includes(key)
    )
      return layerCounts[key] > 0;
    if (key === 'other') return layerCounts.other > 0;
    if (key === 'axes') return layerCounts.axes > 0;
    if (key === 'plan_roi') return layerCounts.plan_roi > 0;
    return sheet.has_masks;
  });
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
      aria-label="Маска монолита КР"
      className="flex flex-none flex-col gap-[var(--s-2)] border-b border-border bg-surface-muted/20 px-[var(--s-4)] py-[var(--s-3)]"
    >
      <div className="flex flex-wrap items-center justify-between gap-[var(--s-2)]">
        <label className="inline-flex cursor-pointer items-center gap-[var(--s-2)] text-xs font-semibold text-text select-none">
          <input
            type="checkbox"
            checked={visible}
            disabled={!canShowOverlay}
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
          <StatusBadge tone={badge.tone}>{badge.label}</StatusBadge>
        </div>
      </div>

      {canShowOverlay && visible && shownLayerKeys.length > 0 && (
        <div className="flex flex-wrap items-center gap-x-[var(--s-3)] gap-y-[var(--s-1)]">
          {shownLayerKeys.map((key) => {
            const style = LAYER_STYLE_BY_KEY[key];
            const count = layerCounts[key];
            return (
              <label
                key={key}
                className="inline-flex cursor-pointer items-center gap-[var(--s-1)] text-xs text-text select-none"
              >
                <input
                  type="checkbox"
                  checked={layers[key]}
                  onChange={() => onToggleLayer(key)}
                  className="accent-accent"
                />
                <span
                  aria-hidden="true"
                  className="inline-block h-[9px] w-[9px] rounded-[2px]"
                  style={{ backgroundColor: style.swatch }}
                />
                <span>
                  {style.label}
                  {count > 0 ? ` (${count})` : ''}
                </span>
              </label>
            );
          })}
        </div>
      )}

      {snapshot && visible && masks && (
        <div className="grid gap-1 text-xs">
          <select
            aria-label="Выделить одну маску"
            className="min-w-0 max-w-full rounded border border-border bg-surface p-1"
            value={focusId}
            onChange={(e) => onFocusMask?.(e.target.value)}
          >
            <option value="">Все включённые слои</option>
            {masks.elements.map((el) => (
              <option key={el.id} value={el.id}>
                {el.id}
                {typeof el.details?.mm === 'number' ? ` · ${el.details.mm} мм` : ''}
                {el.details?.outside === true ? ' · вне плиты' : ''}
              </option>
            ))}
          </select>
          <form
            key={`${sheet.id}:${sheet.updated_at}:${focusId}`}
            className="flex gap-1"
            onSubmit={(event) => {
              event.preventDefault();
              const text = new FormData(event.currentTarget).get('note')?.toString().trim();
              if (text) onNote?.(text);
            }}
          >
            <input
              name="note"
              className="min-w-0 flex-1 rounded border border-border px-1"
              required
              maxLength={400}
              placeholder={focusId ? 'Замечание к маске' : 'Замечание к листу'}
            />
            <Button compact type="submit" disabled={updating}>
              На доработку
            </Button>
          </form>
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

      {sheet.qa_notes.length > 0 && (
        <p className="m-0 text-micro text-warning">QA: {sheet.qa_notes.join('; ')}</p>
      )}

      {updateError && (
        <p className="m-0 text-micro text-danger" role="alert">
          Не удалось обновить статус: {updateError}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-[var(--s-2)] pt-0.5">
        <Button
          type="button"
          variant="primary"
          compact
          disabled={
            updating ||
            !sheet.has_masks ||
            sheet.mask_status === 'approved' ||
            sheet.mask_status === 'pending' ||
            sheet.mask_status === 'failed'
          }
          onClick={() => onSetStatus('approved')}
        >
          Принять маску
        </Button>
        <Button
          type="button"
          variant="default"
          compact
          disabled={
            updating ||
            !sheet.has_masks ||
            sheet.mask_status === 'needs_review' ||
            sheet.mask_status === 'pending'
          }
          onClick={() => onSetStatus('needs_review')}
        >
          На проверку
        </Button>
      </div>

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
