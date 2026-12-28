'use client';

import { useLayoutEffect, useRef, type FC } from 'react';

import type { Camera, ContentSize } from '@/lib/viewer/camera';

interface IPagePaperProps {
  readonly camera: Camera;
  readonly page: ContentSize;
}

/**
 * Бумага под приглушённым чертежом. Сквозь полупрозрачную страницу иначе виден фон рабочей
 * области: лист выглядит серым, а в тёмной теме линии на нём не читаются.
 */
export const PagePaper: FC<IPagePaperProps> = ({ camera, page }) => {
  const paper = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const place = () => {
      const element = paper.current;
      if (!element) return;
      const { scale, offsetX, offsetY } = camera.getState();
      element.style.transform = `translate(${offsetX}px, ${offsetY}px) scale(${scale})`;
    };
    place();
    return camera.subscribe(place);
  }, [camera]);
  return (
    <div
      ref={paper}
      aria-hidden="true"
      data-testid="page-paper"
      className="pointer-events-none absolute top-0 left-0 -z-10 origin-top-left bg-canvas"
      style={{ width: page.width, height: page.height }}
    />
  );
};
