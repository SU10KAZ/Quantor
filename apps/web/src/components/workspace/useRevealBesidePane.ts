'use client';

import { useEffect, useEffectEvent } from 'react';

import { useCompact } from '@/lib/use-compact';
import type { Camera, ContentSize, Viewport } from '@/lib/viewer/camera';
import { revealBox } from '@/lib/viewer/reframe';
import type { NormalizedBounds } from '@/lib/viewer/spatial-index';

import { useRightHidden } from './useRightHidden';

interface IRevealInput {
  /** Что выбрано; `null` - ничего. Новое значение - новый показ. */
  readonly id: string | null;
  readonly boundsOf: (id: string) => NormalizedBounds | null;
  readonly camera: Camera;
  readonly page: ContentSize | null;
  readonly viewportSize: () => Viewport;
}

/**
 * Узкий экран: карточка выбранного открывается рядом с планом и отнимает у него место. Если
 * выбранное осталось за краем, план подъезжает к нему, масштаб прежний.
 */
export const useRevealBesidePane = ({
  id,
  boundsOf,
  camera,
  page,
  viewportSize,
}: IRevealInput): void => {
  const compact = useCompact();
  const open = !useRightHidden();
  const reveal = useEffectEvent((target: string) => {
    const bounds = boundsOf(target);
    if (bounds && page) revealBox(camera, bounds, page, viewportSize());
  });
  const ready = page !== null;
  useEffect(() => {
    if (!compact || !open || id === null || !ready) return undefined;
    // Второй кадр: к нему область плана уже получила новый размер, и лист в ней стоит на месте.
    let frame = requestAnimationFrame(() => {
      frame = requestAnimationFrame(() => reveal(id));
    });
    return () => cancelAnimationFrame(frame);
  }, [compact, open, id, ready]);
};
