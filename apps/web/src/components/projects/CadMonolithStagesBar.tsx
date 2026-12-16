'use client';

import type {
  CadMonolithProfileSummaryRead,
  CadMonolithRevisionRead,
  CadMonolithStageStatusRead,
} from '@quantor/api-client';
import { useMemo, type FC } from 'react';
import Link from 'next/link';

import { Button, cx, StatusBadge, type BadgeTone } from '@/components/ui';
import { isMonolithJobActive, useCreateCadMonolithJob } from '@/lib/cad/monolith-queries';
import { errorMessage, extractCode, extractMessage } from '@/lib/errors';

export interface ICadMonolithStagesBarProps {
  readonly projectId: string;
  readonly revisionId: string;
  readonly data: CadMonolithRevisionRead | null | undefined;
  readonly className?: string;
}

const stageBadgeOf = (
  status: CadMonolithStageStatusRead['status'] | undefined,
): { readonly label: string; readonly tone: BadgeTone } | null => {
  switch (status) {
    case 'ready':
      return { label: 'Готов', tone: 'success' };
    case 'running':
      return { label: 'Идёт', tone: 'accent' };
    case 'needs_review':
      return { label: 'На проверке', tone: 'warning' };
    case 'frozen':
      return { label: 'Заморожен', tone: 'neutral' };
    case 'not_started':
      return { label: 'Не начат', tone: 'neutral' };
    default:
      return null;
  }
};

const profileBadgeOf = (
  profile: CadMonolithProfileSummaryRead,
): { readonly label: string; readonly tone: BadgeTone } => {
  const baseLabel = profile.source === 'ai_calibrated' ? 'Шаблон ИИ' : 'Черновик зонда';
  const overridesCount = profile.overridden_keys?.length ?? 0;
  return {
    label: `${baseLabel} (${overridesCount})`,
    tone: profile.source === 'ai_calibrated' ? 'success' : 'accent',
  };
};

const formatRatio = (done: number, total: number): string =>
  total > 0 ? `${done} / ${total}` : `${done}`;

/**
 * 4-этапная панель управления конвейером маскирования монолита КР (ADR-0058):
 * 1) Масштаб и оси (координатная база)
 * 2) Шаблон монолита (ИИ) и прогон
 * 3) ИИ-проверка и доработка монолита
 * 4) Сверка разделов (заморожена до доведения и приёмки масок монолита)
 */
export const CadMonolithStagesBar: FC<ICadMonolithStagesBarProps> = ({
  projectId,
  revisionId,
  data,
  className,
}) => {
  const createJobMutation = useCreateCadMonolithJob(projectId, revisionId);

  const sortedSheets = useMemo(
    () => [...(data?.sheets ?? [])].sort((a, b) => a.page_index - b.page_index),
    [data?.sheets],
  );

  if (!data) return null;

  const stages = data.pipeline_stages ?? null;
  const stageByNum = new Map<number, CadMonolithStageStatusRead>(
    (stages?.stages ?? []).map((item) => [item.stage, item]),
  );

  const active = isMonolithJobActive(data.latest_job?.status);
  const busy = active || createJobMutation.isPending;

  const totalSheets = data.total_sheets;
  const axesPages = stages?.axes_pages ?? sortedSheets.filter((sheet) => sheet.has_axes).length;
  const scaledPages =
    stages?.scaled_pages ?? sortedSheets.filter((sheet) => sheet.scale_confirmed).length;
  const maskedPages =
    stages?.masked_pages ?? sortedSheets.filter((sheet) => sheet.has_masks).length;
  const aiReviewedPages =
    stages?.ai_reviewed_pages ?? sortedSheets.filter((sheet) => sheet.ai_reviewed).length;
  const approvedPages = stages?.approved_pages ?? data.approved_count;
  const automatic = data.latest_job?.stage_mode === 'auto_masks';
  if (data.latest_job?.stage_mode === 'mask_snapshot' || automatic) {
    return (
      <section className={cx('grid gap-2 rounded border border-border p-3 text-xs', className)}>
        <strong>Монолит КР · {totalSheets} листов</strong>
        <p>
          Оси: {axesPages} · Единый масштаб: {scaledPages} · Маски: {maskedPages} · 3D:{' '}
          {sortedSheets.filter((s) => s.has_mask_3d).length} · Принято: {approvedPages}
        </p>
        <p>
          {automatic
            ? `Без масок: ${totalSheets - maskedPages}. Проверьте замечания и сопоставьте конструкции с PDF. Для поэтажной сборки нужны отметки и толщины.`
            : 'Проверьте контуры на PDF. После исправлений весь том публикуется заново. Предварительные объёмы не входят в сверку.'}
        </p>
        <Link
          className="text-accent underline"
          href={`/projects/${projectId}/building3d?source=masks&list=1&revision=${revisionId}`}
        >
          Приёмка КР · сверить листы с PDF и 3D
        </Link>
        {automatic && data.published_job_id && (
          <>
            <p>
              {approvedPages > 0
                ? 'В томе есть принятые листы. Повторный разбор заблокирован.'
                : 'Quantor проверит том заново. Если изменятся готовые 3D или возникнет ошибка, останется прежний комплект.'}
            </p>
            <Button
              type="button"
              compact
              disabled={busy || approvedPages > 0}
              onClick={() =>
                createJobMutation.mutate({
                  stage_mode: 'auto_masks',
                  previous_job_id: data.published_job_id,
                })
              }
            >
              {busy ? 'Идёт повторный разбор…' : 'Повторить поиск пропущенных планов'}
            </Button>
            {data.latest_job?.status === 'failed' && (
              <p role="alert" className="text-danger">
                Сохранён предыдущий результат. {data.latest_job.error_message}
              </p>
            )}
            {createJobMutation.isError && (
              <p role="alert" className="text-danger">
                {errorMessage(
                  extractCode(createJobMutation.error),
                  extractMessage(createJobMutation.error),
                )}
              </p>
            )}
          </>
        )}
      </section>
    );
  }
  const recognitionPlanPages = stages?.recognition_plan_pages ?? 0;
  const reconciliationFrozen = stages?.reconciliation_frozen !== false;

  const activeProfile = data.active_profile ?? null;
  const profileBadge = activeProfile ? profileBadgeOf(activeProfile) : null;

  const reviewableSheets = sortedSheets.filter(
    (sheet) =>
      sheet.has_masks && (sheet.mask_status === 'needs_review' || sheet.mask_status === 'ready'),
  );
  const targetReviewSheet =
    reviewableSheets.find((sheet) => sheet.mask_status === 'needs_review' && !sheet.ai_reviewed) ??
    reviewableSheets.find((sheet) => sheet.mask_status === 'ready' && !sheet.ai_reviewed) ??
    reviewableSheets.find((sheet) => sheet.mask_status === 'needs_review') ??
    reviewableSheets[0] ??
    null;

  const stage1Badge = stageBadgeOf(stageByNum.get(1)?.status);
  const stage2Badge = stageBadgeOf(stageByNum.get(2)?.status);
  const stage3Badge = stageBadgeOf(stageByNum.get(3)?.status);

  const activeJobLabel =
    data.latest_job?.status === 'queued' ? 'Задание в очереди…' : 'Выполняется этап…';

  return (
    <section
      aria-label="Этапность маскирования монолита КР"
      className={cx(
        'flex flex-col gap-[var(--s-3)] rounded-[var(--radius-sm)] border border-border bg-surface-muted/20 p-[var(--s-3)]',
        className,
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-[var(--s-2)]">
        <div className="flex flex-wrap items-center gap-[var(--s-2)]">
          <span className="text-xs font-semibold text-text">
            Этапность маскирования монолита КР
          </span>
          {recognitionPlanPages > 0 && (
            <StatusBadge tone="neutral" dot={false}>
              ROI планов: {recognitionPlanPages}
            </StatusBadge>
          )}
          {profileBadge && (
            <StatusBadge tone={profileBadge.tone} dot={false}>
              {profileBadge.label}
            </StatusBadge>
          )}
        </div>
        {active && (
          <div role="status">
            <StatusBadge tone="accent">{activeJobLabel}</StatusBadge>
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 gap-[var(--s-2)] md:grid-cols-2 xl:grid-cols-4">
        {/* Этап 1 — Масштаб и оси (координатная база) */}
        <div className="flex flex-col justify-between gap-[var(--s-2)] rounded-[var(--radius-sm)] border border-border bg-surface p-[var(--s-3)]">
          <div className="flex flex-col gap-[var(--s-1)]">
            <div className="flex items-start justify-between gap-[var(--s-2)]">
              <span className="text-xs font-semibold text-text">1. Масштаб и оси</span>
              {stage1Badge && (
                <StatusBadge tone={stage1Badge.tone} dot={false}>
                  {stage1Badge.label}
                </StatusBadge>
              )}
            </div>
            <p className="m-0 text-micro text-muted">
              Координатная база · Оси: {formatRatio(axesPages, totalSheets)} · Масштаб:{' '}
              {formatRatio(scaledPages, totalSheets)}
            </p>
          </div>
          <div className="pt-0.5">
            <Button
              type="button"
              variant="default"
              compact
              disabled={busy}
              onClick={() => createJobMutation.mutate({ stage_mode: 'axes_only', force: true })}
            >
              Построить оси и базу
            </Button>
          </div>
        </div>

        {/* Этап 2 — Шаблон монолита (ИИ) и прогон */}
        <div className="flex flex-col justify-between gap-[var(--s-2)] rounded-[var(--radius-sm)] border border-border bg-surface p-[var(--s-3)]">
          <div className="flex flex-col gap-[var(--s-1)]">
            <div className="flex items-start justify-between gap-[var(--s-2)]">
              <span className="text-xs font-semibold text-text">
                2. Шаблон монолита (ИИ) и прогон
              </span>
              {stage2Badge && (
                <StatusBadge tone={stage2Badge.tone} dot={false}>
                  {stage2Badge.label}
                </StatusBadge>
              )}
            </div>
            <p className="m-0 text-micro text-muted">
              {activeProfile
                ? `${activeProfile.source === 'ai_calibrated' ? 'Шаблон ИИ' : 'Черновик зонда'} · правок: ${activeProfile.overridden_keys?.length ?? 0}`
                : 'Шаблон не собран'}{' '}
              · Маски: {formatRatio(maskedPages, totalSheets)}
            </p>
          </div>
          <div className="pt-0.5">
            <Button
              type="button"
              variant="default"
              compact
              disabled={busy}
              onClick={() =>
                createJobMutation.mutate({ stage_mode: 'calibrate_profile', force: true })
              }
            >
              Собрать шаблон и прогнать
            </Button>
          </div>
        </div>

        {/* Этап 3 — ИИ-проверка и доработка монолита */}
        <div className="flex flex-col justify-between gap-[var(--s-2)] rounded-[var(--radius-sm)] border border-border bg-surface p-[var(--s-3)]">
          <div className="flex flex-col gap-[var(--s-1)]">
            <div className="flex items-start justify-between gap-[var(--s-2)]">
              <span className="text-xs font-semibold text-text">3. ИИ-проверка и доработка</span>
              {stage3Badge && (
                <StatusBadge tone={stage3Badge.tone} dot={false}>
                  {stage3Badge.label}
                </StatusBadge>
              )}
            </div>
            <p className="m-0 text-micro text-muted">
              ИИ-проверка: {formatRatio(aiReviewedPages, totalSheets)} · Принято:{' '}
              {formatRatio(approvedPages, totalSheets)}
            </p>
            {targetReviewSheet === null && (
              <p className="m-0 text-micro text-muted">
                Нет листов со статусом «На проверке» или «Маска готова».
              </p>
            )}
          </div>
          <div className="pt-0.5">
            <Button
              type="button"
              variant="default"
              compact
              disabled={busy || targetReviewSheet === null}
              onClick={() => {
                if (targetReviewSheet === null) return;
                createJobMutation.mutate({
                  stage_mode: 'ai_review',
                  run_ai_review: true,
                  page_indexes: [targetReviewSheet.page_index],
                  force: true,
                  max_iterations: 3,
                });
              }}
            >
              {targetReviewSheet !== null
                ? `Доработать лист ${targetReviewSheet.page_index} (ИИ)`
                : 'Доработать лист (ИИ)'}
            </Button>
          </div>
        </div>

        {/* Этап 4 — Сверка разделов */}
        <div className="flex flex-col justify-between gap-[var(--s-2)] rounded-[var(--radius-sm)] border border-border bg-surface-muted/30 p-[var(--s-3)]">
          <div className="flex flex-col gap-[var(--s-1)]">
            <div className="flex items-start justify-between gap-[var(--s-2)]">
              <span className="text-xs font-semibold text-text">4. Сверка разделов</span>
              {reconciliationFrozen && <StatusBadge tone="neutral">Заморожен</StatusBadge>}
            </div>
            <p className="m-0 text-micro text-muted">
              {reconciliationFrozen
                ? 'К сверке разделов не приступаем до доведения и приёмки масок монолита'
                : 'Сверка разделов доступна после приёмки масок монолита'}
            </p>
          </div>
        </div>
      </div>

      {createJobMutation.isError && (
        <p role="alert" className="m-0 text-xs text-danger [overflow-wrap:anywhere]">
          Не удалось запустить этап монолита КР:{' '}
          {errorMessage(
            extractCode(createJobMutation.error),
            extractMessage(createJobMutation.error),
          )}
        </p>
      )}
    </section>
  );
};
