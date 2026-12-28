import { useLayoutEffect, useRef, type RefObject } from 'react';

import type { Camera, ContentSize, Viewport } from '@/lib/viewer/camera';
import { isWholeSheetVisible, reframeSheet } from '@/lib/viewer/reframe';

interface IInput {
  readonly camera: Camera;
  readonly page: ContentSize | null;
  readonly viewport: () => Viewport;
  /** Правая панель закрыта. */
  readonly panelHidden: boolean;
  /** Узкий экран: панель лежит поверх чертежа, размер области не меняется. */
  readonly compact: boolean;
}

/**
 * Правая панель открылась или закрылась: лист, который был виден целиком, вписывается в новое
 * место. Приближенный участок остаётся там, где был.
 */
export const useSheetRefit = ({ camera, page, viewport, panelHidden, compact }: IInput): void => {
  const size: RefObject<Viewport | null> = useRef(null);
  const seen = useRef(panelHidden);
  // Без списка зависимостей: размер «до» нужен на момент, предшествующий открытию панели.
  useLayoutEffect(() => {
    const before = size.current;
    const after = viewport();
    size.current = after;
    if (seen.current === panelHidden) return;
    seen.current = panelHidden;
    if (compact || !page || !before || !isWholeSheetVisible(camera, page, before)) return;
    reframeSheet(camera, page, before, after);
  });
};
