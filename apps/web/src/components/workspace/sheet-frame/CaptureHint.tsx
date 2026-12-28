'use client';

import type { FC } from 'react';

interface ICaptureHintProps {
  readonly onCancel: () => void;
}

/** Идёт отметка участка: панель с кнопками закрыта, поэтому подсказка и отмена - на плане. */
export const CaptureHint: FC<ICaptureHintProps> = ({ onCancel }) => (
  <div className="absolute inset-x-[var(--s-3)] top-[var(--s-3)] z-20 flex items-center gap-[var(--s-4)] rounded-[var(--radius-sm)] border border-border bg-surface pl-[var(--s-4)] shadow">
    <p role="status" className="min-w-0 flex-1 text-xs">
      Обведите участок пальцем
    </p>
    <button
      type="button"
      onClick={onCancel}
      className="press min-h-11 flex-none touch-manipulation px-[var(--s-4)] text-xs text-accent"
    >
      Отмена
    </button>
  </div>
);
