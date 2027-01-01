'use client';

import type { AiRunResult, ProjectAiPipelineRead } from '@quantor/api-client';
import { useState, type FC } from 'react';

import { Button, Dialog, DialogActions, ErrorState, Skeleton, StatusBadge } from '@/components/ui';
import { cadErrorText } from '@/lib/cad/errors';

import { AiStageCard } from './AiStageCard';
import { AiStageSheetList } from './AiStageSheetList';
import { codexTargets, stageBadge, stageDisplay, stageRows } from './aiPipelineView';
import { useProjectAiPipeline, useRunAiStage, useRunCodexReview } from './useProjectAiPipeline';

/**
 * Проверка контуров CAD: координатная база и разбор, ИИ-контроль и доводка, сверка и верификация,
 * приёмка и 3D-модель. Этапы считаются по всем листам проекта. Запускаются только проверки
 * (этапы 2 и 3); разбор чертежей ведут автопайплайн и кнопки CAD.
 */

export interface IProjectAiStagesProps {
  readonly projectId: string;
  readonly canRun: boolean;
  readonly canOpen: boolean;
}

type Engine = 'claude' | 'codex';

const SELECT =
  'h-[44px] min-w-0 rounded-[var(--radius-sm)] border border-border-control bg-surface px-[var(--s-4)] text-base text-text md:h-[var(--h-ctl)] md:text-sm';

const runText = (result: AiRunResult): string => {
  const skipped = result.skipped.length;
  const base = `Поставлено: ${result.queued}, пропущено: ${skipped}.`;
  return skipped > 0 ? `${base} Например: ${result.skipped[0]?.reason ?? ''}` : base;
};

export const ProjectAiStages: FC<IProjectAiStagesProps> = ({ projectId, canRun, canOpen }) => {
  const query = useProjectAiPipeline(projectId, true);
  const run = useRunAiStage(projectId);
  const codex = useRunCodexReview(projectId);
  const [open, setOpen] = useState<number | null>(null);
  const [choice, setChoice] = useState<Engine>('claude');
  const [pending, setPending] = useState<'review' | 'verify' | 'codex' | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const data: ProjectAiPipelineRead | undefined = query.data;

  if (query.isPending) return <Skeleton className="mb-[var(--s-5)] h-[96px] w-full" />;
  if (query.isError || !data) {
    return (
      <div className="mb-[var(--s-5)]">
        <ErrorState
          title="Не удалось получить этапы проекта"
          onRetry={() => void query.refetch()}
        />
      </div>
    );
  }

  const engine: Engine =
    !data.available && data.codex_available ? 'codex' : data.codex_available ? choice : 'claude';
  const busy = run.isPending || codex.isPending;
  const targets = codexTargets(data);
  const eligible = data.sheets.filter(
    (row) =>
      row.review_available &&
      row.stage2 &&
      row.walls_job_id &&
      !row.stage2.running &&
      !row.stage3?.codex_running &&
      !row.stage3?.claude_running &&
      row.stage1.state !== 'running' &&
      row.style?.state !== 'running',
  );
  const canReview = eligible.some(
    ({ stage2 }) => stage2 && !stage2.exhausted && stage2.state !== 'ok',
  );
  const canVerify = eligible.some(
    ({ stage2, stage3 }) =>
      stage3 &&
      stage3.claude_verdict !== 'ready_for_human_review' &&
      (stage2?.exhausted ||
        (stage2?.last_verdict === 'ready_for_human_review' && !stage2.verdict_stale)),
  );

  const startReview = (): void => {
    setMessage(null);
    run.mutate('review', {
      onSuccess: (result) => setMessage(runText(result)),
      onError: (error) => setMessage(cadErrorText(error)),
    });
  };
  const startVerify = (provider: Engine): void => {
    setMessage(null);
    if (provider === 'claude') {
      run.mutate('verify', {
        onSuccess: (result) => setMessage(runText(result)),
        onError: (error) => setMessage(cadErrorText(error)),
      });
      return;
    }
    codex.mutate(
      targets.flatMap((row) => (row.walls_job_id ? [row.walls_job_id] : [])),
      {
        onSuccess: (result) =>
          setMessage(`Проверка Codex: поставлено ${result.queued}, отказов ${result.failed}.`),
        onError: (error) => setMessage(cadErrorText(error)),
      },
    );
  };

  const reviewDisabled = busy || !canRun || !data.available || !canReview;
  const codexDisabled = busy || !canRun || !data.codex_available || targets.length === 0;
  const claudeDisabled = busy || !canRun || !data.available || !canVerify;
  const verifyDisabled = engine === 'claude' ? claudeDisabled : codexDisabled;
  const blocked =
    pending === 'review' ? reviewDisabled : pending === 'codex' ? codexDisabled : claudeDisabled;
  const confirm = (): void => {
    if (!pending || blocked) return;
    setPending(null);
    if (pending === 'review') startReview();
    else startVerify(pending === 'codex' ? 'codex' : 'claude');
  };
  const expanded = data.stages.find((item) => item.stage === open) ?? null;
  const doneStages = data.stages.filter((item) => stageBadge(item).tone === 'success').length;
  const hasErrors = data.stages.some((item) => item.failed > 0);

  return (
    <section
      aria-label="Проверка контуров CAD"
      className="mb-[var(--s-5)] min-w-0 shrink-0 overflow-hidden rounded-[var(--radius-md)] border border-border-strong bg-surface"
    >
      <header className="flex flex-wrap items-center justify-between gap-[var(--s-3)] border-b border-border bg-surface-muted/35 px-[var(--s-6)] py-[var(--s-3)]">
        <div className="flex items-center gap-[var(--s-3)]">
          <h2 className="m-0 text-sm font-semibold text-text">Проверка контуров CAD</h2>
          <span className="font-mono text-xs text-muted tabular">
            {doneStages} / {data.stages.length}
          </span>
        </div>
        <div className="flex items-center gap-[var(--s-2)]">
          {data.active && <StatusBadge tone="accent">Идёт обработка</StatusBadge>}
          {!data.active && hasErrors && <StatusBadge tone="danger">Есть ошибки</StatusBadge>}
          {!data.active &&
            !hasErrors &&
            doneStages === data.stages.length &&
            data.stages.length > 0 && <StatusBadge tone="success">Все этапы готовы</StatusBadge>}
        </div>
      </header>
      <div className="space-y-2 border-b border-border px-[var(--s-5)] py-[var(--s-4)] text-sm text-muted">
        <div className="flex flex-wrap gap-2">
          {data.automatic && <StatusBadge tone="success">Автозапуск включён</StatusBadge>}
          <StatusBadge tone={data.available ? 'accent' : 'neutral'}>
            {data.available
              ? `Claude · до ${data.max_iterations} кругов правки`
              : 'Claude · недоступен для этого проекта'}
          </StatusBadge>
          <StatusBadge tone={data.codex_available ? 'accent' : 'neutral'}>
            {data.codex_available
              ? 'Codex · доступен для отдельных видов'
              : 'Codex · нет доступных видов'}
          </StatusBadge>
        </div>
        {data.automatic ? (
          <p>
            Для новых томов КР агент уточняет оформление. На планах АР он проверяет контуры и
            предлагает исправления. Вручную можно запустить проверку ранее загруженных видов.
          </p>
        ) : (
          <p>
            Проверяем виды с конструкциями, например планы АР. На листе может быть несколько видов.
            Связь с ИИ проверяется при запуске.
          </p>
        )}
        {canRun && data.available && data.sheets.length > 0 && !canReview && !canVerify && (
          <p>
            Сейчас нет видов для правки. Сверка доступна после успешной правки или исчерпания её
            лимита.
          </p>
        )}
        {!canRun && <p>Только просмотр. Для запуска нужно право на загрузку документов.</p>}
        {data.sheets.length === 0 ? (
          <p>Пока нет видов для проверки. Начните с разбора чертежей в «Обзоре».</p>
        ) : (
          <p>
            Выберите этап, чтобы увидеть листы. Приёмку выполняет инженер. Объёмы считает движок.
          </p>
        )}
      </div>
      <ol className="m-0 grid list-none grid-cols-1 divide-y divide-border p-0 lg:grid-cols-4 lg:divide-x lg:divide-y-0">
        {data.stages.map((stage, index) => {
          const prevStage = index > 0 ? data.stages[index - 1] : undefined;
          const prevDone = prevStage !== undefined && stageBadge(prevStage).tone === 'success';
          return (
            <AiStageCard
              key={stage.stage}
              stage={stage}
              expanded={open === stage.stage}
              panelId="ai-stage-sheets"
              isFirst={index === 0}
              isLast={index === data.stages.length - 1}
              prevDone={prevDone}
              onToggle={() => setOpen(open === stage.stage ? null : stage.stage)}
              actions={
                !canRun ? null : stage.stage === 2 ? (
                  <Button compact disabled={reviewDisabled} onClick={() => setPending('review')}>
                    Запустить ИИ-контроль
                  </Button>
                ) : stage.stage === 3 ? (
                  <div className="flex flex-wrap items-center gap-[var(--s-2)]">
                    <select
                      aria-label="Чем верифицировать"
                      value={engine}
                      onChange={(event) =>
                        setChoice(event.target.value === 'codex' ? 'codex' : 'claude')
                      }
                      className={SELECT}
                    >
                      <option value="claude" disabled={!data.available}>
                        Claude
                      </option>
                      <option value="codex" disabled={!data.codex_available}>
                        {data.codex_available ? 'Codex' : 'Codex (недоступен)'}
                      </option>
                    </select>
                    <Button
                      compact
                      disabled={verifyDisabled}
                      onClick={() => setPending(engine === 'claude' ? 'verify' : 'codex')}
                    >
                      Верифицировать
                    </Button>
                  </div>
                ) : null
              }
            />
          );
        })}
      </ol>
      {canRun && (
        <Dialog
          open={pending !== null}
          onClose={() => setPending(null)}
          title={pending === 'review' ? 'Запустить ИИ-контроль?' : 'Запустить верификацию?'}
          description={
            pending === 'codex'
              ? `Codex получит материалы выбранных проектом видов. Количество видов на проверку — ${targets.length}.`
              : 'Claude получит материалы всех подходящих видов проекта. Сервер определит их при запуске.'
          }
          footer={
            <DialogActions>
              <Button onClick={() => setPending(null)}>Отмена</Button>
              <Button variant="primary" onClick={confirm} disabled={blocked}>
                Подтвердить запуск
              </Button>
            </DialogActions>
          }
        >
          <p className="text-sm text-muted">
            Проверка может быть платной. Убедитесь, что передача изображений чертежей и данных
            проекта разрешена.
          </p>
          {blocked && <p role="status">Состояние проекта изменилось. Запуск недоступен.</p>}
        </Dialog>
      )}
      {message && (
        <p
          role="status"
          className="m-0 border-t border-border bg-surface-muted/30 px-[var(--s-6)] py-[var(--s-3)] text-xs text-muted"
        >
          {message}
        </p>
      )}
      {expanded && (
        <div id="ai-stage-sheets" className="border-t border-border">
          <AiStageSheetList
            projectId={projectId}
            canOpen={canOpen}
            stageTitle={stageDisplay(expanded).title}
            rows={stageRows(data, expanded.stage)}
          />
        </div>
      )}
    </section>
  );
};
