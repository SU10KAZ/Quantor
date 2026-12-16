'use client';

import { useEffect, useRef, type RefObject } from 'react';

import type { RenderBackend } from '@/lib/viewer/backend';
import type { Camera } from '@/lib/viewer/camera';
import { surfaceRegionFor } from '@/lib/viewer/surface';

import type { ViewportSheet } from './DrawingViewport';

const SIZE = 192;
const ZOOM = 3;

export const SourceLens = ({
  backend,
  camera,
  page,
  host,
}: {
  backend: RenderBackend;
  camera: Camera;
  page: ViewportSheet;
  host: RefObject<HTMLDivElement | null>;
}) => {
  const lens = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = host.current;
    const box = lens.current;
    if (!element || !box) return;
    let timer: number | undefined;
    let request: AbortController | undefined;
    let shown: HTMLCanvasElement | undefined;
    const hide = () => {
      window.clearTimeout(timer);
      request?.abort();
      box.hidden = true;
      if (shown) shown.width = 0;
      shown = undefined;
      box.replaceChildren();
    };
    const move = (event: PointerEvent) => {
      hide();
      if (event.buttons || event.target !== element) return;
      const bounds = element.getBoundingClientRect();
      const x = event.clientX - bounds.left;
      const y = event.clientY - bounds.top;
      const state = camera.getState();
      const px = (x - state.offsetX) / state.scale;
      const py = (y - state.offsetY) / state.scale;
      if (px < 0 || py < 0 || px > page.width || py > page.height) return;
      const scale = state.scale * ZOOM;
      const view = { scale, offsetX: SIZE / 2 - px * scale, offsetY: SIZE / 2 - py * scale };
      const pixelRatio = Math.min(3, window.devicePixelRatio || 1);
      const region = surfaceRegionFor(page, view, { width: SIZE, height: SIZE }, pixelRatio, 0);
      if (!region) return;
      timer = window.setTimeout(() => {
        request = new AbortController();
        const { signal } = request;
        const canvas = document.createElement('canvas');
        backend
          .render({ pageIndex: page.pageIndex, scale, canvas, signal, pixelRatio, region })
          .then(() => {
            if (signal.aborted) {
              canvas.width = 0;
              return;
            }
            shown = canvas;
            Object.assign(canvas.style, {
              position: 'absolute',
              left: `${view.offsetX + region.x * scale}px`,
              top: `${view.offsetY + region.y * scale}px`,
              width: `${region.width * scale}px`,
              height: `${region.height * scale}px`,
            });
            box.style.left = `${Math.max(0, x + SIZE + 16 <= bounds.width ? x + 16 : x - SIZE - 16)}px`;
            box.style.top = `${Math.max(0, Math.min(bounds.height - SIZE, y - SIZE / 2))}px`;
            box.replaceChildren(canvas);
            box.hidden = false;
          })
          .catch(() => {
            canvas.width = 0;
          });
      }, 75);
    };
    const unsubscribe = camera.subscribe(hide);
    element.addEventListener('pointermove', move);
    element.addEventListener('pointerdown', hide);
    element.addEventListener('pointerleave', hide);
    return () => {
      unsubscribe();
      element.removeEventListener('pointermove', move);
      element.removeEventListener('pointerdown', hide);
      element.removeEventListener('pointerleave', hide);
      hide();
    };
  }, [backend, camera, host, page]);

  return (
    <div
      ref={lens}
      hidden
      aria-hidden="true"
      style={{ width: SIZE, height: SIZE }}
      className="pointer-events-none absolute overflow-hidden rounded-full bg-canvas-well shadow-lg ring-1 ring-current"
    />
  );
};
