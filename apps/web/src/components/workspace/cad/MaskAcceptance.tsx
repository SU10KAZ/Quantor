'use client';

import Link from 'next/link';

import { Button } from '@/components/ui';
import { reviewSteps, reviewState } from '@/lib/cad/manual-mask-review';

import { FrameReview } from './FrameReview';
import type { IWorkspaceCadMonolith } from './types';

type Props = IWorkspaceCadMonolith & {
  review: NonNullable<IWorkspaceCadMonolith['review']>;
  /** Роль без права на запись листает замечания и слои, но не решает по листу. */
  canEdit?: boolean;
};

/** Указатель отмечает только переход к месту на PDF, не решение инженера. */
export function MaskAcceptance({
  sheet,
  review,
  updating,
  jobActive,
  masksLoading,
  masksError,
  masks,
  visible,
  onVisibleChange,
  onSetStatus,
  onClearMarks,
  focusId,
  sourcePreview,
  layerCounts,
  canEdit = true,
}: Props) {
  const { step, next, show, comparison } = review;
  const current = step === null ? undefined : reviewSteps[step];
  const count = current?.layers.reduce((sum, key) => sum + layerCounts[key], 0);
  const status = reviewState(sheet, review.snapshotId);
  const busy = updating || !!jobActive;
  const loaded = !masksLoading && !masksError && !!masks?.elements.length;
  const ready = step === reviewSteps.length;
  const draft = review.drawing || !!review.draft;
  const frames = sheet.review_frames ?? [];
  const marks = sheet.marks ?? [];
  const open = frames.flatMap((frame, i) => (frame.resolved ? [] : [i]));
  const selected = review.selectedFrame ?? -1;
  const at = open.indexOf(selected);
  const target = at < 0 ? open[0] : selected;
  const canNavigate = !busy && !draft && loaded;
  const locate = (index: number | undefined) => {
    if (draft || index === undefined) return;
    review.locateFrame(index);
  };
  return (
    <div className="grid min-w-0 gap-3">
      <div className="flex flex-wrap justify-between gap-2">
        {draft ? (
          <span className="text-muted">Сохраните замечание или отмените ввод</span>
        ) : (
          <Link prefetch={false} href={review.href} className="text-accent underline">
            ← Приёмка КР
          </Link>
        )}
        <span className="text-muted">
          Принято в томе: {review.accepted} из {review.total}
        </span>
      </div>
      {marks.length > 0 && onClearMarks && (
        <div
          role="group"
          aria-label="Отметки на листе без масок"
          className="grid min-w-0 gap-2 rounded border border-border bg-surface p-3"
        >
          <strong className="text-warning">Отметки на листе без масок · {marks.length}</strong>
          <ul className="grid gap-1 [overflow-wrap:anywhere]">
            {marks.map((mark, i) => (
              <li key={i}>{mark}</li>
            ))}
          </ul>
          <p>
            Если новое построение не сочтёт этот лист планом, оно остановится, чтобы отметки не
            пропали. Перенесите нужное и снимите их: замечания удалятся, рамки закроются.
          </p>
          {canEdit && (
            <Button disabled={busy || draft} onClick={onClearMarks}>
              Снять отметки
            </Button>
          )}
        </div>
      )}
      {status === 'approved' ? (
        canEdit && (
          <Button disabled={busy || draft} onClick={() => onSetStatus('needs_review')}>
            Вернуть на проверку
          </Button>
        )
      ) : status === 'blocked' ? (
        <p>Нет готовой маски для приёмки. Проверьте исходный PDF.</p>
      ) : (
        <>
          {review.drawing ? (
            <div className="grid gap-2">
              <strong role="status">
                Обведите проблемное место на PDF, удерживая кнопку мыши.
              </strong>
              <Button onClick={review.cancelFrame}>Отмена · Esc</Button>
            </div>
          ) : canEdit && !review.draft ? (
            <Button
              disabled={busy || (!review.snapshotId && !!masksError)}
              onClick={review.startFrame}
            >
              Отметить на PDF
            </Button>
          ) : null}
          <div className="grid gap-2 rounded border border-border bg-surface p-3">
            {status === 'recheck' && step === null && (
              <>
                <strong className="text-warning">Повторная сверка</strong>
                <p>Появилась новая публикация. Проверьте прежние замечания на PDF.</p>
              </>
            )}
            {status === 'returned' && (
              <>
                <strong className="text-warning">На доработке · сверить исправления</strong>
                {next && (
                  <Button disabled={busy || draft} onClick={review.nextPage}>
                    Следующий лист → {next}
                  </Button>
                )}
              </>
            )}
            {target !== undefined &&
              (open.length > 1 || (status === 'recheck' && step === null)) && (
                <div role="group" aria-label="Открытые замечания" className="grid min-w-0 gap-1">
                  {open.length > 1 && (
                    <div aria-live="polite" className="text-xs">
                      {at < 0 ? (
                        `Открытых замечаний: ${open.length}`
                      ) : (
                        <>
                          <strong>
                            №{selected + 1} · {at + 1} из {open.length} открытых
                          </strong>
                          <p className="max-h-24 overflow-auto whitespace-pre-wrap [overflow-wrap:anywhere]">
                            {frames[selected]?.comment}
                          </p>
                        </>
                      )}
                    </div>
                  )}
                  <div className="flex flex-wrap items-center gap-1">
                    {at >= 0 && open.length > 1 && (
                      <Button
                        compact
                        aria-label="Предыдущее замечание"
                        disabled={!canNavigate || at === 0}
                        onClick={() => locate(open[at - 1])}
                      >
                        ←
                      </Button>
                    )}
                    <Button compact disabled={!canNavigate} onClick={() => locate(target)}>
                      К замечанию №{target + 1}
                    </Button>
                    {at >= 0 && open.length > 1 && (
                      <Button
                        compact
                        aria-label="Следующее замечание"
                        disabled={!canNavigate || at === open.length - 1}
                        onClick={() => locate(open[at + 1])}
                      >
                        →
                      </Button>
                    )}
                  </div>
                </div>
              )}
            {comparison && !draft && at >= 0 && (
              <FrameReview
                // Повторная обводка - запись: без права остаётся только сравнение.
                comparison={canEdit ? comparison : { ...comparison, launch: undefined }}
                number={selected + 1}
              />
            )}
            {step === null ? (
              <>
                <strong>Проверка по PDF · {reviewSteps.length} шага</strong>
                <p>
                  Сначала сверьте оси. Затем проверьте плиты, стены и лестницы. Ищите и то, что
                  обводка пропустила.
                </p>
                <Button
                  variant="primary"
                  disabled={busy || !loaded || draft}
                  onClick={() => show(0)}
                >
                  Начать со сверки осей
                </Button>
              </>
            ) : (
              <>
                <div className="flex gap-1" aria-hidden="true">
                  {reviewSteps.map((item, i) => (
                    <span
                      key={item.title}
                      className={`h-1 flex-1 rounded ${i < step ? 'bg-success' : i === step ? 'bg-accent' : 'bg-border'}`}
                    />
                  ))}
                </div>
                <strong aria-live="polite">
                  {current
                    ? `${step + 1} из ${reviewSteps.length} · ${current.title}`
                    : 'Решение по всему листу'}
                </strong>
                {current ? (
                  <>
                    <p>{current.hint}</p>
                    {current.layers.includes('stair_review') && layerCounts.stair_review > 0 && (
                      <p>
                        Зон лестниц на растре: {layerCounts.stair_review}. Бирюзовый пунктир
                        отмечает ступени со знаком разрыва. Сверьте границы проёма отдельно.
                      </p>
                    )}
                    {current.layers.includes('vertical_review') &&
                      layerCounts.vertical_review > 0 && (
                        <p>
                          Вертикали за сеткой осей: {layerCounts.vertical_review}. Оранжевый пунктир
                          отмечает возможные стены и колонны. Сверьте их с PDF.
                        </p>
                      )}
                    {current.layers.includes('review') && review.stairsHref && (
                      <Link
                        href={review.stairsHref}
                        target="_blank"
                        rel="noopener"
                        prefetch={false}
                        className="text-accent underline"
                      >
                        Сверить лестницу в 3D ↗
                      </Link>
                    )}
                    {count === 0 && (
                      <p className="text-warning">
                        Слой пуст. Проверьте, есть ли эти элементы на PDF.
                      </p>
                    )}
                    {step === 0 && !sheet.scale_confirmed && (
                      <p className="text-warning">
                        Единый масштаб не подтверждён. Сверьте каждый вид.
                      </p>
                    )}
                  </>
                ) : (
                  <>
                    <p>
                      Сверьте лист целиком. Приёмка обводки не утверждает пробную 3D-модель и
                      объёмы.
                    </p>
                    {open.length > 0 && (
                      <div role="group" aria-label="Приёмка закроет" className="grid min-w-0 gap-1">
                        <strong className="text-warning">
                          Приёмка закроет открытые комментарии · {open.length}
                        </strong>
                        <ul className="grid max-h-40 gap-1 overflow-auto overscroll-contain">
                          {open.map((index) => (
                            <li key={index}>
                              <button
                                type="button"
                                disabled={!canNavigate}
                                onClick={() => locate(index)}
                                className="w-full rounded px-1 text-left [overflow-wrap:anywhere] hover:bg-surface-muted max-md:min-h-[44px]"
                              >
                                №{index + 1} · {frames[index]?.comment}
                              </button>
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </>
                )}
                <div className="flex flex-wrap gap-2">
                  <Button
                    compact
                    disabled={busy || draft}
                    onClick={() => show(step === 0 ? null : step - 1)}
                  >
                    Назад
                  </Button>
                  <Button
                    compact
                    disabled={busy || (draft && sourcePreview)}
                    onClick={() => onVisibleChange(!visible)}
                  >
                    {visible ? 'Только PDF' : 'Вернуть обводку'}
                  </Button>
                </div>
                {ready && review.frameArea ? (
                  <Button disabled={busy || draft} onClick={() => show(step)}>
                    Вернуться к листу целиком
                  </Button>
                ) : focusId ? (
                  <Button disabled={busy || draft} onClick={() => show(step)}>
                    Вернуться к сверке слоя
                  </Button>
                ) : ready && !canEdit ? (
                  <p className="text-muted">Решение по листу принимает инженер с правом правки.</p>
                ) : (
                  <Button
                    variant="primary"
                    disabled={busy || !loaded || !visible || sourcePreview || draft}
                    onClick={() => (ready ? review.accept() : show(step + 1))}
                  >
                    {updating && !draft
                      ? 'Сохраняем…'
                      : ready
                        ? next
                          ? `Принять лист → лист ${next}`
                          : 'Принять весь лист'
                        : 'Сверено · далее →'}
                  </Button>
                )}
              </>
            )}
          </div>
        </>
      )}
      {sheet.qa_notes.length > 0 && (
        <details className="text-xs text-muted">
          <summary className="cursor-pointer">Диагностика листа · {sheet.qa_notes.length}</summary>
          <ul className="mt-2 grid gap-2 [overflow-wrap:anywhere]">
            {sheet.qa_notes.map((note, i) => (
              <li key={i}>{note}</li>
            ))}
          </ul>
        </details>
      )}
      <div className="grid min-w-0 gap-2">
        <strong aria-live="polite">Комментарии на листе · {frames.length}</strong>
        {!frames.length && <p className="text-muted">Сохранённые комментарии появятся здесь.</p>}
        {frames.map((frame, i) => (
          <button
            key={i}
            type="button"
            aria-current={selected === i ? 'true' : undefined}
            className="grid min-w-0 gap-1 rounded border border-border p-2 text-left hover:border-accent hover:bg-surface-muted aria-current:border-accent aria-current:bg-surface-muted"
            disabled={draft}
            onClick={() => locate(i)}
          >
            <span className="flex items-center justify-between gap-2 text-xs">
              <strong className={frame.resolved ? 'text-muted' : 'text-danger'}>
                №{i + 1} ·{' '}
                {frame.resolved
                  ? 'Закрыт'
                  : frame.snapshot_id &&
                      review.snapshotId &&
                      frame.snapshot_id !== review.snapshotId
                    ? 'Сверить заново'
                    : 'На доработке'}
              </strong>
              <span className="text-accent">Показать ↗</span>
            </span>
            <span className="text-sm whitespace-pre-wrap [overflow-wrap:anywhere]">
              {frame.comment}
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}
