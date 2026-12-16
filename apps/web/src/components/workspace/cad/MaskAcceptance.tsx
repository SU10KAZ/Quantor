'use client';

import Link from 'next/link';

import { Button } from '@/components/ui';
import { reviewSteps, reviewState } from '@/lib/cad/manual-mask-review';

import type { IWorkspaceCadMonolith } from './types';

type Props = IWorkspaceCadMonolith & { review: NonNullable<IWorkspaceCadMonolith['review']> };

/** Сверка слоёв локальна и живёт только до изменения версии листа. Решение сохраняет сервер. */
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
  focusId,
  sourcePreview,
  layerCounts,
}: Props) {
  const { step, next, show } = review;
  const current = step === null ? undefined : reviewSteps[step];
  const count = current?.layers.reduce((sum, key) => sum + layerCounts[key], 0);
  const status = reviewState(sheet);
  const busy = updating || !!jobActive;
  const loaded = !masksLoading && !masksError && !!masks?.elements.length;
  const ready = step === reviewSteps.length;
  const draft = review.drawing || !!review.draft;
  const frames = sheet.review_frames ?? [];
  return (
    <div className="grid min-w-0 gap-3">
      <div className="flex flex-wrap justify-between gap-2">
        <Link prefetch={false} href={review.href} className="text-accent underline">
          ← Приёмка КР
        </Link>
        <span className="text-muted">
          Принято в томе: {review.accepted} из {review.total}
        </span>
      </div>
      {status === 'approved' ? (
        <Button disabled={busy} onClick={() => onSetStatus('needs_review')}>
          Вернуть на проверку
        </Button>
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
          ) : !review.draft ? (
            <Button disabled={busy} onClick={review.startFrame}>
              Отметить на PDF
            </Button>
          ) : null}
          <div className="grid gap-2 rounded border border-border bg-surface p-3">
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
                  <p>
                    Сверьте лист целиком.{' '}
                    {status === 'returned' && 'Приёмка закроет все комментарии к листу.'} Приёмка
                    обводки не утверждает пробную 3D-модель и объёмы.
                  </p>
                )}
                <div className="flex flex-wrap gap-2">
                  <Button
                    compact
                    disabled={busy || draft}
                    onClick={() => show(step === 0 ? null : step - 1)}
                  >
                    Назад
                  </Button>
                  <Button compact disabled={busy} onClick={() => onVisibleChange(!visible)}>
                    {visible ? 'Только PDF' : 'Вернуть обводку'}
                  </Button>
                </div>
                {focusId ? (
                  <Button disabled={busy || draft} onClick={() => show(step)}>
                    Вернуться к сверке слоя
                  </Button>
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
      <div className="grid min-w-0 gap-2">
        <strong aria-live="polite">Комментарии на листе · {frames.length}</strong>
        {!frames.length && <p className="text-muted">Сохранённые комментарии появятся здесь.</p>}
        {frames.map((frame, i) => (
          <button
            key={i}
            type="button"
            className="grid min-w-0 gap-1 rounded border border-border p-2 text-left hover:border-accent hover:bg-surface-muted"
            disabled={draft}
            onClick={() => review.locateFrame(frame.bbox_norm)}
          >
            <span className="flex items-center justify-between gap-2 text-xs">
              <strong className={frame.resolved ? 'text-muted' : 'text-danger'}>
                №{i + 1} · {frame.resolved ? 'Закрыт' : 'На доработке'}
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
