'use client';

import { useLayoutEffect, useRef, useState } from 'react';

import { Button } from '@/components/ui';
import { REMARK_BADGE_HEIGHT } from '@/lib/cad/remarks-painter';
import type { Camera, ContentSize } from '@/lib/viewer/camera';
import {
  clamp,
  toScreenRect,
  type NormalizedRect,
  type ScreenRect,
} from '@/lib/viewer/coordinates';

import type { IFrameIssue } from './types';

const GAP = 12;
const MARGIN = 8;

/** Место рядом с рамкой в координатах области просмотра, не всего окна. */
export function placeFrameComment(box: ScreenRect, card: ContentSize, viewport: ContentSize) {
  const right = box.x + box.width;
  const bottom = box.y + box.height;
  const above = box.y - REMARK_BADGE_HEIGHT - card.height;
  const options = [
    { free: viewport.width - right - card.width, x: right + GAP, y: box.y },
    { free: box.x - card.width, x: box.x - GAP - card.width, y: box.y },
    { free: viewport.height - bottom - card.height, x: box.x, y: bottom + GAP },
    { free: above, x: box.x, y: above - GAP },
  ];
  const at =
    options.find((p) => p.free >= GAP + MARGIN) ??
    options.reduce((a, b) => (a.free >= b.free ? a : b));
  return {
    x: clamp(at.x, MARGIN, Math.max(MARGIN, viewport.width - card.width - MARGIN)),
    y: clamp(at.y, MARGIN, Math.max(MARGIN, viewport.height - card.height - MARGIN)),
  };
}

interface Props {
  camera: Camera;
  page: ContentSize;
  rect: NormalizedRect;
  number: number;
  busy: boolean;
  error: string | null;
  issue?: IFrameIssue;
  rechecking?: boolean;
  hidden?: boolean;
  initialText?: string;
  onText?: (text: string) => void;
  onCancel: () => void;
  onSave: (text: string) => void;
}

export function MaskFramePopover({
  camera,
  page,
  rect,
  number,
  busy,
  error,
  issue,
  rechecking,
  hidden,
  initialText,
  onText,
  onCancel,
  onSave,
}: Props) {
  const [comment, setComment] = useState(initialText ?? '');
  useLayoutEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, []);
  const card = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  useLayoutEffect(() => {
    const node = card.current;
    const host = node?.parentElement;
    if (!node || !host || hidden) return;
    const place = () => {
      const { scale, offsetX, offsetY } = camera.getState();
      const box = toScreenRect(rect, {
        x: offsetX,
        y: offsetY,
        width: page.width * scale,
        height: page.height * scale,
        rotation: 0,
      });
      const { x, y } = placeFrameComment(
        box,
        { width: node.offsetWidth, height: node.offsetHeight },
        { width: host.clientWidth, height: host.clientHeight },
      );
      node.style.transform = `translate(${x}px, ${y}px)`;
    };
    place();
    const unsubscribe = camera.subscribe(place);
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(place) : null;
    observer?.observe(host);
    observer?.observe(node);
    return () => {
      unsubscribe();
      observer?.disconnect();
    };
  }, [camera, page.width, page.height, rect, hidden]);

  useLayoutEffect(() => {
    if (!hidden && !busy) input.current?.focus({ preventScroll: true });
  }, [hidden, busy]);

  if (hidden) return null;
  return (
    <div
      ref={card}
      role="dialog"
      aria-label={`Комментарий к рамке №${number}`}
      className="absolute top-0 left-0 z-30 max-h-[calc(100%-16px)] w-[268px] max-w-[calc(100%-16px)] overflow-auto overscroll-contain rounded-lg border border-border-strong bg-surface-raised p-3 text-sm text-text shadow-[var(--shadow-2)]"
      onKeyDown={(event) => {
        event.stopPropagation();
        if (event.key === 'Escape' && !busy && !event.nativeEvent.isComposing) onCancel();
      }}
    >
      <form
        className="grid gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (!busy && !issue && comment.trim()) onSave(comment.trim());
        }}
      >
        <label className="grid gap-2 font-medium">
          <span>
            <span aria-hidden="true" className="mr-2 text-danger">
              №{number}
            </span>
            Что не так?
          </span>
          <textarea
            ref={input}
            required
            rows={3}
            maxLength={1000}
            value={comment}
            readOnly={busy}
            onChange={(event) => {
              setComment(event.target.value);
              onText?.(event.target.value);
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
                event.preventDefault();
                event.currentTarget.form?.requestSubmit();
              }
            }}
            placeholder="Например: здесь пропущен проём"
            className="min-w-0 w-full resize-y rounded border border-border bg-surface p-2 text-sm font-normal text-text"
          />
        </label>
        {issue ? (
          <p role="alert" className="text-xs text-warning">
            {issue.message} Текст можно скопировать.
          </p>
        ) : error ? (
          <p role="alert" className="text-xs text-danger [overflow-wrap:anywhere]">
            Не удалось сохранить: {error}
          </p>
        ) : rechecking ? (
          <p className="text-xs">Сверьте рамку с текущими контурами перед сохранением.</p>
        ) : null}
        <div className="flex flex-wrap justify-end gap-2">
          <Button type="button" disabled={busy} onClick={onCancel}>
            Отмена
          </Button>
          {issue ? (
            (issue.recheck || issue.refresh) && (
              <Button
                key="review"
                type="button"
                disabled={busy}
                onClick={issue.recheck ?? issue.refresh}
              >
                {issue.recheck ? 'Перепроверить на PDF' : 'Обновить лист'}
              </Button>
            )
          ) : (
            <Button key="save" type="submit" variant="primary" disabled={busy || !comment.trim()}>
              {busy ? 'Сохраняем…' : rechecking ? 'Сохранить после сверки' : 'Сохранить'}
            </Button>
          )}
        </div>
      </form>
    </div>
  );
}
