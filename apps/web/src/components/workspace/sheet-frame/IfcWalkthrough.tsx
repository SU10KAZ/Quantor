'use client';

import { useEffect, useMemo, useRef, useState } from 'react';

import { Button } from '@/components/ui';
import { maskApprovalBlock, maskCheckBlock } from '@/components/workspace/cad/mask-approval';
import type {
  IWorkspaceCadMonolith,
  IWorkspaceSheetApproval,
} from '@/components/workspace/cad/types';
import { ifcGuide } from '@/lib/cad/ifc-guide';
import { reviewSteps } from '@/lib/cad/manual-mask-review';
import { maskRect } from '@/lib/cad/mask-review';
import type { NormalizedRect } from '@/lib/viewer/coordinates';

import { viewportSize } from './regions';
import type { useSheetScreen } from './useSheetScreen';
import { isTyping, sheetStepOf } from './sheet-keys';

type Mask = IWorkspaceCadMonolith;
type Review = NonNullable<Mask['review']>;
interface Stop {
  key: string;
  step: number | null;
  title: string;
  hint: string;
  id?: string;
  frame?: number;
}

function route(masks: Mask['masks'], frames: Mask['sheet']['review_frames']): Stop[] {
  const stops: Stop[] = [];
  if (!masks) return stops;
  frames?.forEach((frame, i) => {
    if (!frame.resolved)
      stops.push({
        key: 'frame' + i,
        step: null,
        frame: i,
        title: 'Замечание №' + (i + 1),
        hint: frame.comment,
      });
  });
  ifcGuide(masks).forEach(({ title, hint, targets }, step) => {
    stops.push({ key: 'step' + step, step, title, hint });
    targets.forEach(({ id, cause, detail }, index) => {
      stops.push({
        key: 'mask:' + id,
        id,
        step,
        title: cause,
        hint: [title + ' · место ' + (index + 1) + ' из ' + targets.length, detail]
          .filter(Boolean)
          .join(' · '),
      });
    });
  });
  stops.push({
    key: 'finish',
    step: reviewSteps.length,
    title: 'Решение по листу',
    hint: 'Сверьте лист целиком. Приёмка относится к контурам КР. После приёмки для пересчёта тома потребуется вернуть лист на проверку.',
  });
  return stops;
}

// Рамка того же элемента на повёрнутой странице. За краем PDF ничего не сохраняем.
export function targetBox(mask: Pick<Mask, 'masks'>, id?: string): NormalizedRect | null {
  const data = mask.masks;
  if (!id || !data) return null;
  const matches = data.elements.filter((el) => el.id === id);
  if (matches.length !== 1 || !matches[0]) return null;
  const rect = maskRect(data, matches[0]);
  if (!rect) return null;
  const { x, y, width, height } = rect;
  const box: NormalizedRect = [
    Math.max(0, x),
    Math.max(0, y),
    Math.min(1, x + width),
    Math.min(1, y + height),
  ];
  return box.every(Number.isFinite) && box[2] > box[0] && box[3] > box[1] ? box : null;
}

interface Props {
  mask: Mask;
  review: Review;
  approval: IWorkspaceSheetApproval | null;
  canDecide: boolean;
  ready: boolean;
  split: boolean;
  onFit: () => void;
  onExit: () => void;
}

export function IfcWalkthrough({
  mask,
  review,
  approval,
  canDecide,
  ready,
  split,
  onFit,
  onExit,
}: Props) {
  const { sheet, masks } = mask;
  const stops = useMemo(() => route(masks, sheet.review_frames), [masks, sheet.review_frames]);
  const [cursor, setCursor] = useState('');
  const index = Math.max(
    0,
    stops.findIndex((item) => item.key === cursor),
  );
  const stop = stops[index];
  // Не меняем текущую цель, когда к началу очереди добавился сохранённый комментарий.
  if (cursor === '' && stop) setCursor(stop.key);
  const final = stop?.key === 'finish';
  const accepted = sheet.mask_status === 'approved';
  const draft = review.draft || review.drawing;
  const busy = !!draft || mask.updating;
  const problem = !ready ? 'Открываем PDF…' : maskCheckBlock(mask);
  const locked = busy || !!problem;
  const box = useMemo(() => targetBox({ masks }, stop?.id), [masks, stop?.id]);
  const shown = useRef('');
  const [all, setAll] = useState(false);
  const [confirmation, setConfirmation] = useState('');
  const confirm = confirmation !== '' && confirmation === sheet.updated_at;
  const show = () => {
    if (!stop || locked) return;
    review.show(stop.step);
    if (stop.frame != null) review.locateFrame(stop.frame);
    else if (stop.id && box) {
      mask.onFocusMask?.(stop.id, true);
      mask.onFitMask?.(stop.id);
    } else onFit();
  };
  // Данные страницы и геометрия PDF приходят независимо. При зуме камеру не трогаем.
  useEffect(() => {
    if (!stop || locked || accepted) return;
    const token = [sheet.updated_at, stop.key, split].join('/');
    if (shown.current === token) return;
    shown.current = token;
    show();
  });
  useEffect(() => {
    const resize = () => {
      if (!locked && !accepted) {
        if (all || !mask.visible) onFit();
        else if (stop?.id && box && mask.focusId === stop.id) mask.onFitMask?.(stop.id);
        else if (stop?.frame != null) review.locateFrame(stop.frame);
        else onFit();
      }
    };
    window.addEventListener('resize', resize);
    return () => window.removeEventListener('resize', resize);
  });
  const move = (delta: number) => {
    const next = stops[index + delta];
    if (!next || locked || accepted) return;
    setConfirmation('');
    setAll(false);
    setCursor(next.key);
  };
  const close = approval?.closes ?? [];
  const canWrite = canDecide && approval?.byMask;
  const current = stop?.id && mask.focusId === stop.id;
  const note = () => {
    if (review.drawing) review.cancelFrame();
    else if (!accepted && canWrite && !locked) {
      setConfirmation('');
      if (current && mask.visible && box && review.startFrameAt) review.startFrameAt(box);
      else review.startFrame();
    }
  };
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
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
  const title = accepted ? 'Лист принят' : (stop?.title ?? 'Проверка IFC');
  const specific = stop?.id || stop?.frame != null;
  return (
    <section
      aria-label="Проверка IFC"
      className="shrink-0 border-t border-border-strong bg-surface text-text"
    >
      <div className="flex h-1 gap-0.5" aria-hidden="true">
        {reviewSteps.map(({ title }, i) => (
          <span
            key={title}
            className={
              'flex-1 ' +
              (accepted || i < (stop?.step ?? -1)
                ? 'bg-success'
                : i === stop?.step
                  ? 'bg-accent'
                  : 'bg-border')
            }
          />
        ))}
      </div>
      <div className="mx-auto grid max-w-[1680px] gap-2 px-3 py-2 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center lg:gap-6 lg:px-5 lg:py-3">
        <div
          className="max-h-[22dvh] min-w-0 overflow-auto text-sm [overflow-wrap:anywhere]"
          aria-live="polite"
        >
          <p className="text-xs font-medium text-muted">
            Лист {sheet.page_index} · В томе принято {review.accepted} из {review.total}
            {!accepted && stop && (
              <>
                {' '}
                ·{' '}
                {stop.step === null
                  ? 'Комментарии'
                  : final
                    ? 'Итог'
                    : 'Этап ' + (stop.step + 1) + ' из ' + reviewSteps.length}{' '}
                · Шаг {index + 1} из {stops.length}
                <span className="max-lg:hidden"> · ← → шаги{canWrite && ' · M / Ь замечание'}</span>
              </>
            )}
          </p>
          <h2 className="my-0.5 text-base font-semibold">{title}</h2>
          {accepted ? (
            <p>
              {approval?.nextLabel
                ? 'Можно перейти к следующему листу.'
                : 'В очереди тома больше нет доступных листов.'}
            </p>
          ) : review.drawing ? (
            <p>Обведите место замечания на PDF. Esc отменяет рамку.</p>
          ) : review.draft ? (
            <p>Введите комментарий в поле на листе и сохраните его.</p>
          ) : problem ? (
            <p role="status">{problem}</p>
          ) : (
            <>
              <p>
                {stop?.id &&
                  (box
                    ? current && mask.visible
                      ? 'Сверьте синий контур с PDF. '
                      : 'Верните выделение кнопкой «К месту». '
                    : 'Точной привязки нет. ')}
                {stop?.hint}
              </p>
              {stop?.id && <p className="text-xs text-muted">Элемент {stop.id}</p>}
              {final && close.length > 0 && (
                <div className="text-warning">
                  <strong>Приёмка закроет замечания · {close.length}</strong>
                  {close.map((text) => (
                    <p key={text}>{text}</p>
                  ))}
                </div>
              )}
              {final && block && <p>{block}</p>}
            </>
          )}
          {!split && (
            <p className="text-xs text-muted">3D для этого листа недоступно. Сверяйте с PDF.</p>
          )}
          {!canWrite && !accepted && <p>Только просмотр</p>}
          {mask.updateError && (
            <p role="alert" className="text-danger">
              {mask.updateError}
            </p>
          )}
        </div>
        <div className="flex min-w-0 flex-col gap-1">
          <div className="flex flex-wrap items-center justify-center gap-1 text-xs lg:justify-end">
            <Button compact disabled={busy} onClick={onExit}>
              К листу
            </Button>
            {!accepted && (
              <>
                <Button
                  compact
                  disabled={locked}
                  onClick={() => mask.onVisibleChange(!mask.visible)}
                >
                  {mask.visible ? 'Только PDF' : 'С контурами'}
                </Button>
                <Button
                  compact
                  disabled={locked}
                  onClick={() => {
                    if (specific && (all || !mask.visible || (!!stop?.id && !current))) {
                      show();
                      setAll(false);
                    } else {
                      onFit();
                      setAll(true);
                    }
                  }}
                >
                  {specific && (all || !mask.visible || (!!stop?.id && !current))
                    ? 'К месту'
                    : 'Весь лист'}
                </Button>
              </>
            )}
            {approval?.nextLabel && (
              <Button compact disabled={busy} onClick={approval.onNext}>
                {accepted ? 'Следующий лист' : close.length ? 'Дальше без приёмки' : 'Отложить'}
              </Button>
            )}
          </div>
          {!accepted && (
            <div className="flex items-center justify-center gap-1 lg:justify-end">
              <Button className="min-h-11" disabled={locked || !index} onClick={() => move(-1)}>
                ← Назад
              </Button>
              {canWrite && (
                <Button
                  className="min-h-11"
                  disabled={!!review.draft || mask.updating || (!review.drawing && !!problem)}
                  onClick={note}
                  aria-keyshortcuts="M"
                  title="Замечание · M / Ь"
                >
                  {review.drawing ? 'Отмена' : 'Замечание'}
                </Button>
              )}
              {final ? (
                canWrite && (
                  <Button
                    variant="primary"
                    className="min-h-11 min-w-28"
                    disabled={locked || !!block || !!approval.block}
                    onClick={(e) => {
                      if (e.detail > 1) return;
                      if (close.length && !confirm) {
                        setConfirmation(sheet.updated_at);
                        return;
                      }
                      approval.onApprove();
                    }}
                  >
                    {mask.updating ? 'Сохраняем…' : confirm ? 'Закрыть и принять' : 'Принять лист'}
                  </Button>
                )
              ) : (
                <Button
                  variant="primary"
                  className="min-h-11 min-w-24 lg:min-w-36"
                  disabled={locked || !stop}
                  onClick={(e) => {
                    if (e.detail <= 1) move(1);
                  }}
                >
                  Дальше →
                </Button>
              )}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}

export function sheetGuideOf(screen: ReturnType<typeof useSheetScreen>) {
  const {
    shown,
    measuring,
    editControls,
    searchParams,
    mask,
    decision,
    setQuery,
    approval,
    viewportSheet,
    backend,
    renderError,
    errorCode,
    content,
    loading,
    cadMode,
    cad,
    camera,
  } = screen;
  const onAction: typeof decision.onAction = (kind, button) => {
    if (kind === 'check' && mask?.review && !mask.review.draft && !mask.review.drawing) {
      setQuery({ guide: 'ifc', screen: 'cad' });
    } else decision.onAction(kind, button);
  };
  const enabled =
    shown && !measuring.on && !editControls.editing && searchParams.get('guide') === 'ifc';
  const footer =
    enabled && mask?.review && mask.sheet.has_masks ? (
      <IfcWalkthrough
        key={mask.sheet.id + ':' + mask.review.snapshotId}
        mask={mask}
        review={mask.review}
        approval={approval}
        ready={
          !!viewportSheet && !!backend && !renderError && !errorCode && !content.isError && !loading
        }
        canDecide={cadMode.allowed}
        split={!!cad.mask3d && cad.beside}
        onFit={() => {
          if (viewportSheet) camera.fitPage(viewportSheet, viewportSize());
        }}
        onExit={() => {
          mask.review?.show(null);
          setQuery({ guide: null, side: null });
        }}
      />
    ) : null;
  return { guided: footer !== null, footer, onAction };
}
