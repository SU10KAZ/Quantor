'use client';

import type { FC } from 'react';

import { Button, Skeleton } from '@/components/ui';
import { CadAiReviewPanel } from './CadAiReviewPanel';
import { CadOutlineReviewPanel } from './CadOutlineReviewPanel';

import { ConstructionsHintsResult } from './ConstructionsHintsResult';
import { ConstructionsLevels } from './ConstructionsLevels';
import { ConstructionsTotals } from './ConstructionsTotals';
import { ConstructionsVor } from './ConstructionsVor';
import type { IWorkspaceCadConstructions } from './types';

interface IConstructionsPanelProps extends IWorkspaceCadConstructions {
  /** Режим «Правка»: есть расчёт, перестройка по замечаниям и высоты листа. */
  readonly editing?: boolean;
  /** В «Правку» можно перейти: в проверке подсказываем, где пересчёт. */
  readonly canEdit?: boolean;
  /** Меняется при отказе от несохранённого: поля высот начинаются заново. */
  readonly session?: number;
}

/**
 * Раздел «Конструкции»: свод кладки и монолита листа (ADR-0038). Нет результата расчёта - текст по
 * статусу задания; пока задание идёт, панель сама опрашивает сервер. Запуски и высоты - в «Правке».
 * Величины считает сервер; «не определено» показывается текстом, а не нулём.
 */
export const ConstructionsPanel: FC<IConstructionsPanelProps> = ({
  status,
  data,
  notReadyText,
  loadError,
  onReload,
  calculating,
  actionError,
  recomputeFailure = null,
  onCompute,
  levelsSaving,
  onSaveLevels,
  activeGroup,
  onSelectGroup,
  vor,
  showOutlineReview,
  rebuild,
  reconvert,
  editing = false,
  canEdit = false,
  session = 0,
}) => {
  if (status === 'loading') {
    return (
      <div
        role="status"
        aria-label="Загрузка конструкций"
        className="flex flex-col gap-[var(--s-3)]"
      >
        <Skeleton className="h-[20px] w-[60%]" />
        <Skeleton className="h-[16px] w-[80%]" />
      </div>
    );
  }

  if (status === 'error') {
    return (
      <div role="alert" className="flex flex-col gap-[var(--s-3)] text-xs text-danger">
        <span>Не удалось загрузить конструкции. {loadError}</span>
        <Button compact className="self-start max-md:h-[44px]" onClick={onReload}>
          Повторить
        </Button>
      </div>
    );
  }

  const editHint = !editing && canEdit && (
    <p className="text-xs text-muted">Расчёт, перестройка и высоты листа — в «Правке».</p>
  );
  const action = (label: string, variant: 'primary' | 'default') => (
    <Button
      variant={variant}
      disabled={calculating}
      className="self-start max-md:h-[44px]"
      onClick={onCompute}
    >
      {label}
    </Button>
  );

  const calculatingNote = calculating && (
    <p role="status" className="text-xs text-muted">
      {data === null ? 'Конструкции считаются. Результат появится здесь сам.' : 'Пересчёт идёт…'}
    </p>
  );
  // Показан прежний результат, а свежий пересчёт упал: об этом сказано заметно.
  const recomputeFailed = !calculating && recomputeFailure !== null && (
    <p
      role="alert"
      data-testid="constructions-recompute-failed"
      className="rounded-md border border-danger px-[var(--s-3)] py-[var(--s-2)] text-xs text-danger"
    >
      Пересчёт не удался: {recomputeFailure}
    </p>
  );
  const failure = actionError !== null && (
    <p role="alert" className="text-xs text-danger">
      {actionError}
    </p>
  );

  if (status === 'not-ready' || data === null) {
    return (
      <div className="flex min-w-0 flex-col gap-[var(--s-4)]" data-testid="constructions-not-ready">
        {!calculating && <p className="text-xs text-muted">{notReadyText}</p>}
        {calculatingNote}
        {failure}
        {editing ? action('Посчитать конструкции', 'primary') : editHint}
      </div>
    );
  }

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-6)]" data-testid="constructions-panel">
      <div className="flex min-w-0 flex-col gap-[var(--s-3)]">
        <p className="text-xs text-muted">
          Конструкций на листе: <span className="text-text">{data.summary.total_count}</span>
        </p>
        {calculatingNote}
        {recomputeFailed}
        {failure}
        {editing ? action('Пересчитать', 'default') : editHint}
        {editing && rebuild && (
          <Button
            disabled={calculating || rebuild.pending || rebuild.count === 0}
            className="self-start max-md:h-[44px] max-md:w-full"
            onClick={rebuild.onRebuild}
          >
            {`Перестроить по замечаниям (${rebuild.count})`}
          </Button>
        )}
        {editing && reconvert && (
          <Button
            disabled={calculating || reconvert.pending || reconvert.count === 0}
            className="self-start max-md:h-[44px] max-md:w-full"
            onClick={reconvert.onReconvert}
          >
            {`Повторить PDF→DXF по замечаниям (${reconvert.count})`}
          </Button>
        )}
        {reconvert?.queued && (
          <p role="status" className="text-xs text-muted">
            Повторное преобразование с подсказками поставлено в очередь.
          </p>
        )}
      </div>
      {data.hints_applied && data.hints_applied.length > 0 && (
        <ConstructionsHintsResult hints={data.hints_applied} />
      )}
      {showOutlineReview && <CadOutlineReviewPanel wallsJobId={data.walls_job_id} />}
      {showOutlineReview && <CadAiReviewPanel wallsJobId={data.walls_job_id} />}
      <ConstructionsLevels
        // Значения высот пришли другими (сохранение, пересчёт): поля начинаются заново.
        key={`${session}:${JSON.stringify(data.sheet_levels)}`}
        data={data}
        readOnly={!editing}
        saving={levelsSaving}
        onSave={onSaveLevels}
      />
      <ConstructionsTotals data={data} activeGroup={activeGroup} onSelectGroup={onSelectGroup} />
      {vor && <ConstructionsVor vor={vor} />}
    </div>
  );
};
