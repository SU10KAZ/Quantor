'use client';

import { useEffect, useRef, useState, type FC } from 'react';

import { cx } from '@/components/ui';
import { useDocumentBackend } from '@/components/viewer/useDocumentBackend';
import { placeRegion } from '@/lib/cad/remark-place';
import type { BboxPt, RemarkState } from '@/lib/cad/remarks';
import { useContentUrl } from '@/lib/queries';
import type { PageRegion, RenderBackend } from '@/lib/viewer/backend';

interface IRemarkPlaceProps {
  revisionId: string;
  pageIndex: number;
  bbox: BboxPt;
  state: RemarkState;
  /** Документ и лист: доступное имя картинки. */
  label: string;
}

/** Размер места, пока он неизвестен (элемент ещё не разложен). */
const FALLBACK_BOX = { width: 720, height: 540 };
/** Выше двойной плотности растр миниатюры только занимает память. */
const MAX_PIXEL_RATIO = 2;

/**
 * Место замечания: фрагмент листа вокруг рамки. Рисует тот же движок, что и рабочая область
 * (pdf.js грузится динамически, документ живёт в общем кеше на два файла и закрывается при
 * вытеснении). Поворот листа отрисовщик применяет сам, `bbox_pt` уже в повёрнутых координатах.
 */
export const RemarkPlace: FC<IRemarkPlaceProps> = ({
  revisionId,
  pageIndex,
  bbox,
  state,
  label,
}) => {
  const content = useContentUrl(revisionId);
  const { backend, errorCode } = useDocumentBackend(content.data?.url ?? null);
  const host = useRef<HTMLDivElement>(null);
  const [drawn, setDrawn] = useState<{ backend: RenderBackend; region: PageRegion } | null>(null);
  const [failed, setFailed] = useState<RenderBackend | null>(null);
  const [x0, y0, x1, y1] = bbox;

  useEffect(() => {
    const element = host.current;
    if (element === null || backend === null) return undefined;
    const controller = new AbortController();
    const { signal } = controller;
    const canvas = document.createElement('canvas');
    void (async () => {
      try {
        const page = await backend.geometry(pageIndex);
        if (signal.aborted) return;
        const { region, scale } = placeRegion([x0, y0, x1, y1], page, {
          width: element.clientWidth || FALLBACK_BOX.width,
          height: element.clientHeight || FALLBACK_BOX.height,
        });
        await backend.render({
          pageIndex,
          scale,
          canvas,
          signal,
          region,
          pixelRatio: Math.min(MAX_PIXEL_RATIO, window.devicePixelRatio || 1),
        });
        if (signal.aborted) {
          canvas.width = 0;
          return;
        }
        // Отрисовщик задаёт размер в пикселях; здесь растр вписывается в место, как и рамка над ним.
        canvas.removeAttribute('style');
        canvas.className = 'absolute inset-0 h-full w-full object-contain';
        element.replaceChildren(canvas);
        setDrawn({ backend, region });
      } catch {
        if (!signal.aborted) setFailed(backend);
      }
    })();
    return () => {
      controller.abort();
      canvas.width = 0;
      element.replaceChildren();
    };
  }, [backend, pageIndex, x0, y0, x1, y1]);

  const broken = content.isError || errorCode !== null || (backend !== null && failed === backend);
  const region = backend !== null && drawn?.backend === backend ? drawn.region : null;

  // Рисунка нет - нет и пустой рамки под него: место названо словами в строке рядом.
  if (broken) {
    return (
      <p role="status" className="text-sm text-muted">
        Фрагмент листа не открылся
      </p>
    );
  }

  return (
    <div className="relative h-[240px] min-w-0 overflow-hidden rounded-[var(--radius-xs)] bg-surface shadow-[var(--shadow-1)] sm:h-[380px] lg:h-[280px] xl:h-auto xl:min-h-[380px] xl:flex-1">
      <div ref={host} className="absolute inset-0" />
      {region !== null && (
        <svg
          role="img"
          aria-label={`Место замечания: ${label}`}
          viewBox={`${region.x} ${region.y} ${region.width} ${region.height}`}
          preserveAspectRatio="xMidYMid meet"
          className="pointer-events-none absolute inset-0 h-full w-full"
        >
          <rect
            x={x0}
            y={y0}
            width={x1 - x0}
            height={y1 - y0}
            strokeWidth={3}
            vectorEffect="non-scaling-stroke"
            fillOpacity={0.14}
            className={cx(
              state === 'open'
                ? 'fill-[var(--sheet-ink-danger)] stroke-[var(--sheet-ink-danger)]'
                : 'fill-[var(--sheet-ink)] stroke-[var(--sheet-ink)]',
            )}
          />
        </svg>
      )}
      {region === null && (
        <p
          role="status"
          className="absolute inset-0 grid place-items-center px-[var(--s-5)] text-center text-xs text-muted"
        >
          Загружаем фрагмент листа…
        </p>
      )}
    </div>
  );
};
