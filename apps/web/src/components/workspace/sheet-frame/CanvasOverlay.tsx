'use client';

import type { FC, ReactNode } from 'react';

import { cx } from '@/components/ui';

interface ICanvasOverlayProps {
  /** Полоса инструментов: слева внизу. */
  readonly strip: ReactNode;
  /** План закрыт 3D: слева у него список этажей, внизу подписи цветов - их не закрываем. */
  readonly over3d?: boolean;
  /** Карточка листа: справа внизу, а когда рядом с полосой тесно - над ней. */
  readonly children: ReactNode;
}

/** Нижний край чертежа. Щелчки мимо полосы и карточки достаются чертежу. */
export const CanvasOverlay: FC<ICanvasOverlayProps> = ({ strip, over3d = false, children }) => (
  <div
    data-testid="canvas-overlay"
    className={cx(
      'pointer-events-none absolute inset-x-[var(--s-5)] z-30 flex flex-wrap-reverse items-start gap-[var(--s-4)] max-md:inset-x-[var(--s-4)]',
      over3d
        ? 'bottom-[56px] justify-end'
        : 'bottom-[var(--s-5)] justify-between max-md:bottom-[var(--s-4)]',
    )}
  >
    <div className="max-w-full min-w-0">{strip}</div>
    <div className={cx('max-w-full min-w-0 empty:hidden', !over3d && 'ml-auto')}>{children}</div>
  </div>
);
