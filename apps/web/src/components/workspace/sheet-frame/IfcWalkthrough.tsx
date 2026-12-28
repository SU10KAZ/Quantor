'use client';

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

import { useCompact } from '@/lib/use-compact';
import { useGuideQueue } from './useGuideQueue';
import { GuideViewport } from './GuideViewport';
import { GuideActions } from './GuideActions';
import { GuideLinks } from './GuideLinks';
import { Button } from '@/components/ui';
import { maskApprovalBlock, maskCheckBlock } from '@/components/workspace/cad/mask-approval';
import type { IWorkspaceCadMonolith } from '@/components/workspace/cad/types';
import {
  type IQuestion,
  answersOf,
  questions,
  unanswered,
  targetBox,
} from '@/lib/cad/ifc-questions';

import { viewportSize } from './regions';
import type { useSheetScreen } from './useSheetScreen';
import { isTyping, sheetStepOf } from './sheet-keys';

type Mask = IWorkspaceCadMonolith;
type Review = NonNullable<Mask['review']>;
type Screen = ReturnType<typeof useSheetScreen>;
export type GuideView = 'split' | 'plan' | '3d';

interface Props {
  projectId: string;
  screen: Screen;
  mask: Mask;
  review: Review;
  footer: HTMLElement | null;
  onTools: (element: HTMLDivElement | null) => void;
  view: GuideView;
  onView: (mode: GuideView) => void;
  navigation: HTMLElement;
  onExit: (back: boolean) => void;
}

const tap = 'min-h-11 min-w-11 shrink-0 whitespace-nowrap';
export function IfcWalkthrough({
  projectId,
  screen,
  mask,
  review,
  footer,
  onTools,
  view,
  onView,
  navigation,
  onExit,
}: Props) {
  const compact = useCompact();
  const { camera, viewportSheet, approval, cad } = screen;
  const { sheet, masks } = mask;
  const queue = useGuideQueue(projectId, screen, sheet, review.snapshotId);
  const progress = queue.progress ?? review;
  const stops = useMemo(
    () => questions(masks, sheet, review.snapshotId),
    [masks, sheet, review.snapshotId],
  );
  const answers = answersOf(sheet, review.snapshotId);
  const todo = unanswered(stops, answers);
  const [cursor, setCursor] = useState(() =>
    review.recovered ? review.recovered.question || 'finish' : '',
  );
  const frameIndex = Number(screen.searchParams.get('frameIndex') ?? -1);
  const linkedFrame =
    screen.searchParams.get('frameVersion') === sheet.updated_at
      ? sheet.review_frames?.[frameIndex]
      : undefined;
  const linked = !cursor && linkedFrame && !linkedFrame.resolved;
  const reviewedFrame = linked && !stops.some((q) => q.frame === frameIndex);
  const stop: IQuestion | undefined = reviewedFrame
    ? {
        key: 'preview',
        step: null,
        frame: frameIndex,
        title: 'Рамка №' + (frameIndex + 1),
        hint: linkedFrame.comment,
      }
    : (stops.find((q) => (linked ? q.frame === frameIndex : q.key === cursor)) ??
      todo ??
      stops.at(-1));
  const index = stop ? stops.indexOf(stop) : 0;
  const final = stop?.key === 'finish';
  const accepted = sheet.mask_status === 'approved';
  const count = stops.filter((q) => answers[q.key] !== undefined).length;
  const answered = stop && answers[stop.key] !== undefined;
  const busy = !!(queue.loading || review.draft || review.drawing || mask.updating);
  const canWrite = !!(
    screen.cadMode.allowed &&
    approval?.byMask &&
    review.answer &&
    review.snapshotId
  );
  const split = !!cad.mask3d && cad.beside;
  const failed = screen.renderError || screen.errorCode || screen.content.isError;
  const problem = failed
    ? 'Не удалось открыть PDF.'
    : !viewportSheet || !screen.backend || screen.loading
      ? 'Открываем PDF…'
      : (maskCheckBlock(mask) ?? (!stop ? 'Проверьте версию листа.' : null));
  const locked = busy || !!problem;
  const box = useMemo(() => targetBox(masks, stop?.id), [masks, stop?.id]);
  const shown = useRef('');
  const [all, setAll] = useState(false);
  const [confirmation, setConfirmation] = useState('');
  const confirm = confirmation !== '' && confirmation === sheet.updated_at;
  const onFit = () => {
    if (viewportSheet) camera.fitPage(viewportSheet, viewportSize());
  };
  const show = () => {
    if (!stop || locked) return;
    review.show(stop.step);
    if (stop.frame != null) review.locateFrame(stop.frame);
    else if (stop.id && box) {
      mask.onFocusMask?.(stop.id, true);
      mask.onFitMask?.(stop.id);
    } else onFit();
  };
  useEffect(() => {
    if (!stop || locked || accepted) return;
    const token = [sheet.updated_at, stop.key, split, view].join('/');
    if (shown.current === token) return;
    shown.current = token;
    show();
  });
  useEffect(() => {
    const resize = () => {
      if (locked || accepted || view === '3d') return;
      if (all || !mask.visible) onFit();
      else if (stop?.id && box && mask.focusId === stop.id) mask.onFitMask?.(stop.id);
      else if (stop?.frame != null) review.locateFrame(stop.frame);
      else onFit();
    };
    window.addEventListener('resize', resize);
    return () => window.removeEventListener('resize', resize);
  });
  const go = (key: string) => {
    setConfirmation('');
    setAll(false);
    setCursor(key);
  };
  const resumed = useRef(false);
  useEffect(() => {
    const draft = review.recovered;
    if (
      resumed.current ||
      !draft ||
      !canWrite ||
      locked ||
      accepted ||
      linked ||
      !review.startAnswerFrame
    )
      return;
    const q = stops.find((s) => s.key === (draft.question || 'finish'));
    if (!q) return;
    resumed.current = true;
    if (stop?.key !== q.key) return;
    review.startAnswerFrame(draft.question, draft.rect);
  });
  const move = (delta: number) => {
    if (reviewedFrame) return;
    const next = stops[index + delta];
    if (next && !locked && !accepted) go(next.key);
  };
  const current = !!stop?.id && mask.focusId === stop.id;
  const note = () => {
    if (reviewedFrame) return;
    if (review.drawing) review.cancelFrame();
    else if (!accepted && canWrite && !locked && stop) {
      setConfirmation('');
      if (view === '3d') onView('split');
      review.startAnswerFrame?.(final ? '' : stop.key, current && mask.visible ? box : null);
    }
  };
  // Сохранённая рамка — ответ на текущий вопрос. Кнопки навигации сами ничего не пишут.
  const annotating = useRef<string | null>(null);
  useEffect(() => {
    if (review.draft || review.drawing) {
      annotating.current = stop?.key ?? null;
      return;
    }
    if (mask.updating) return;
    const previous = annotating.current;
    annotating.current = null;
    if (previous && previous === stop?.key && answers[previous] && !mask.updateError)
      go(todo?.key ?? 'finish');
  });
  // Новый контур уже виден после отрисовки. До неё меняем и обработчик M,
  // иначе быстрое нажатие берёт рамку предыдущего вопроса или открывает обводку.
  useLayoutEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.target instanceof Element && e.target.closest('[role=menu]')) return;
      if (
        e.code === 'KeyM' &&
        !e.defaultPrevented &&
        !e.ctrlKey &&
        !e.metaKey &&
        !e.altKey &&
        !e.shiftKey &&
        !e.repeat &&
        !isTyping(e.target) &&
        !document.querySelector('[role="dialog"]') &&
        canWrite &&
        !accepted &&
        !locked
      ) {
        e.preventDefault();
        e.stopImmediatePropagation();
        note();
        return;
      }
      const delta = sheetStepOf(e);
      if (!delta) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      if (!e.repeat) move(delta);
    };
    window.addEventListener('keydown', key, true);
    return () => window.removeEventListener('keydown', key, true);
  });
  const block = maskApprovalBlock(mask);
  const close = approval?.closes ?? [];
  const specific = stop?.id || stop?.frame != null;
  const showTarget = specific && (all || !mask.visible || (!!stop?.id && !current));
  const fitTarget = () => {
    if (showTarget) show();
    else onFit();
    setAll(!showTarget);
  };
  const answer = () => {
    if (!stop || locked || !canWrite || final || answered) return;
    const next = unanswered(stops, answers, stop.key)?.key ?? 'finish';
    review.answer?.(stop.key, () => go(next));
  };
  const action = () => {
    if (!approval || locked || !canWrite || !final || todo || block || approval.block) return;
    if (close.length && !confirm) {
      setConfirmation(sheet.updated_at);
      return;
    }
    approval.onApprove(queue.after);
  };

  return (
    <>
      {createPortal(
        <>
          <div className="min-w-0 px-1 max-lg:flex-1">
            {queue.file && (
              <span
                className="block truncate max-w-[24vw] text-muted max-lg:hidden"
                title={queue.file}
              >
                {queue.file}
              </span>
            )}
            <strong className="block leading-tight">
              Лист {sheet.page_index} ·{' '}
              {accepted
                ? 'Принят'
                : !stop
                  ? 'Проверка IFC'
                  : reviewedFrame
                    ? 'Замечание'
                    : final
                      ? 'Итог'
                      : 'Вопрос ' + (index + 1) + ' из ' + Math.max(stops.length - 1, 0)}
            </strong>
            <div className="text-muted leading-tight">
              {canWrite ? 'Ответов ' + count : 'Только просмотр'} · Принято {progress.accepted} из{' '}
              {progress.total}
            </div>
          </div>
          {!accepted && !reviewedFrame && (
            <>
              <Button
                compact
                className={tap}
                aria-label="Предыдущий вопрос"
                disabled={locked || !index}
                onClick={() => move(-1)}
              >
                ←
              </Button>
              <Button
                compact
                className={tap}
                aria-label="Следующий вопрос"
                disabled={locked || !stop || final}
                onClick={() => move(1)}
              >
                →
              </Button>
            </>
          )}
          <GuideActions
            compact={compact}
            busy={busy}
            onExit={() => onExit(false)}
            next={
              queue.next && queue.onNext
                ? {
                    label: (accepted ? 'Далее' : 'Отложить') + ' · ' + queue.next,
                    onClick: queue.onNext,
                  }
                : undefined
            }
            pdf={
              !split || view !== '3d'
                ? {
                    fit: fitTarget,
                    available: !!viewportSheet,
                    target: !!showTarget,
                    visible: mask.visible,
                    toggle: () => mask.onVisibleChange(!mask.visible),
                  }
                : undefined
            }
          />
          {!compact && !split && <span className="shrink-0">3D недоступно</span>}
        </>,
        navigation,
      )}
      <GuideViewport
        screen={screen}
        mask={mask}
        split={split}
        busy={busy}
        compact={compact}
        view={view}
        onTools={onTools}
        onView={(mode) => {
          setAll(false);
          onView(mode);
        }}
        fitTarget={fitTarget}
        showTarget={!!showTarget}
      />
      {accepted && !queue.next && <GuideLinks projectId={projectId} />}
      {final && todo && (
        <Button className={tap + ' w-full'} compact disabled={locked} onClick={() => go(todo.key)}>
          К пропущенному
        </Button>
      )}
      {(queue.error || mask.updateError || (!busy && problem)) && (
        <div role="alert" className="flex items-center gap-2 px-3 py-1 text-sm text-danger">
          {queue.error || mask.updateError || problem}
          {failed ? (
            <Button compact onClick={() => window.location.reload()}>
              Повторить
            </Button>
          ) : (
            (mask.masksError || mask.updateError) && (
              <Button compact disabled={busy} onClick={review.retryLoad}>
                Обновить
              </Button>
            )
          )}
        </div>
      )}
      {canWrite && !accepted && stops.length > 1 && (
        <progress
          className="block h-1 w-full accent-accent"
          aria-label="Ответы по листу"
          max={stops.length - 1}
          value={count}
        />
      )}
      {footer &&
        createPortal(
          <section
            aria-label="Проверка IFC"
            className="mx-auto flex w-full max-w-[1640px] flex-col items-center gap-2 px-3 py-2 md:flex-row md:justify-between md:gap-5 md:px-5"
          >
            <div
              aria-live="polite"
              className="max-h-[18dvh] w-full min-w-0 overflow-y-auto overscroll-contain text-sm [overflow-wrap:anywhere]"
            >
              <h2 className="font-semibold">
                {accepted
                  ? 'Лист принят'
                  : review.drawing
                    ? 'Где расхождение? Обведите участок на PDF.'
                    : review.draft
                      ? 'Что нужно исправить? Укажите в комментарии.'
                      : stop?.title}
              </h2>
              {!accepted && !review.drawing && !review.draft && (
                <>
                  {stop?.id && (
                    <span>
                      {box
                        ? current && mask.visible
                          ? 'Сверьте синий контур. '
                          : 'Верните выделение кнопкой «К месту». '
                        : 'Нет однозначной привязки. '}
                      Элемент {stop.id} ·{' '}
                    </span>
                  )}
                  {stop?.hint}
                  {final && todo && <p>Сначала ответьте на пропущенные вопросы.</p>}
                  {final && block && !todo && <p>{block}</p>}
                  {final && !!close.length && (
                    <div className="text-warning">
                      <strong>Приёмка закроет замечания · {close.length}</strong>
                      {close.map((text) => (
                        <p key={text}>{text}</p>
                      ))}
                    </div>
                  )}
                </>
              )}
            </div>
            {reviewedFrame && (
              <Button className={tap} disabled={locked} onClick={() => go(todo?.key ?? 'finish')}>
                Продолжить проверку
              </Button>
            )}
            {!accepted && !reviewedFrame && canWrite && !review.draft && (
              <div className="flex shrink-0 flex-wrap justify-center gap-2">
                {final && !todo && !!close.length && !review.drawing ? (
                  <Button
                    className={tap}
                    disabled={locked}
                    onClick={() => {
                      if (queue.next && queue.onNext) queue.onNext();
                      else onExit(true);
                    }}
                  >
                    Оставить на доработке
                  </Button>
                ) : (
                  <Button
                    className={tap}
                    disabled={!review.drawing && locked}
                    onClick={note}
                    aria-keyshortcuts="M"
                    title="Замечание · M / Ь"
                  >
                    {review.drawing ? 'Отмена' : 'Есть замечание'}
                  </Button>
                )}
                {!review.drawing &&
                  (final ? (
                    <Button
                      className={tap}
                      variant="primary"
                      disabled={locked || !!todo || !!block || !!approval?.block}
                      onClick={(e) => {
                        if (e.detail <= 1) action();
                      }}
                    >
                      {mask.updating
                        ? 'Сохраняем…'
                        : confirm
                          ? 'Закрыть и принять'
                          : 'Принять лист'}
                    </Button>
                  ) : (
                    <Button
                      className={tap + ' min-w-28'}
                      variant="primary"
                      disabled={locked || !!answered}
                      onClick={(e) => {
                        if (e.detail <= 1) answer();
                      }}
                    >
                      {mask.updating
                        ? 'Сохраняем…'
                        : answered
                          ? answers[stop.key]
                            ? 'Отмечено'
                            : 'Сверено ✓'
                          : 'Сверено'}
                    </Button>
                  ))}
              </div>
            )}
          </section>,
          footer,
        )}
    </>
  );
}
