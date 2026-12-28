'use client';

import { useEffect, useRef, type FC } from 'react';

import type { Camera } from '@/lib/viewer/camera';
import { placeViewportPage, toScreenPoint } from '@/lib/viewer/coordinates';

import type { IPlanLabel } from './underground-shapes';

interface IPlanLabelsProps {
  readonly camera: Camera;
  readonly page: { readonly width: number; readonly height: number };
  readonly labels: readonly IPlanLabel[];
}

/**
 * Подписи точек: «начало» участка и номера точек стыка. Едут за листом мимо состояния React, как и
 * слои просмотрщика (ADR-0004).
 */
export const UndergroundPlanLabels: FC<IPlanLabelsProps> = ({ camera, page, labels }) => {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const place = () => {
      const placement = placeViewportPage(page, camera.getState());
      labels.forEach((label, index) => {
        const element = host.current?.children[index];
        if (!(element instanceof HTMLElement)) return;
        const at = toScreenPoint({ x: label.point[0], y: label.point[1] }, placement);
        element.style.transform = `translate(${at.x + 8}px, ${at.y - 26}px)`;
      });
    };
    place();
    return camera.subscribe(place);
  }, [camera, page, labels]);
  return (
    <div
      ref={host}
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 overflow-hidden"
    >
      {labels.map((label) => (
        <span
          key={label.key}
          className="absolute top-0 left-0 rounded-[var(--radius-xs)] bg-[var(--sheet-ink)] px-[var(--s-2)] text-micro font-semibold text-[var(--region-tag-text)]"
        >
          {label.text}
        </span>
      ))}
    </div>
  );
};
