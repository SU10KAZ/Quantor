import type { FC } from 'react';

import { cx } from '@/components/ui';
import type { IProgressSegment, ProgressKey } from '@/lib/project-progress';

/** Цвета полосы - те же, что у значков состояния (`SheetStatusMark`). */
const PROGRESS_FILLS: Readonly<Record<ProgressKey, string>> = {
  done: 'bg-fill-success',
  review: 'bg-fill-warning',
  failed: 'bg-fill-danger',
  running: 'bg-accent',
  idle: 'bg-fill-idle',
};

interface ISheetStatesBarProps {
  readonly segments: readonly IProgressSegment[];
  /** Высота и скругление. */
  readonly className: string;
  /** Главная полоса проекта: вырастает при показе, а пока листы считаются, по ней идёт блик. */
  readonly live?: boolean;
}

/** Полоса листов по состояниям: ширина части - доля листов. */
export const SheetStatesBar: FC<ISheetStatesBarProps> = ({ segments, className, live = false }) => (
  <div
    role="img"
    aria-label={segments.map((segment) => `${segment.label}: ${segment.count}`).join(', ')}
    className={cx('relative flex gap-[3px] overflow-hidden', live && 'animate-bar-grow', className)}
  >
    {segments
      .filter((segment) => segment.count > 0)
      .map((segment) => (
        <span
          key={segment.key}
          data-segment={segment.key}
          className={cx('min-w-[3px] basis-0', PROGRESS_FILLS[segment.key])}
          // Доля зависит от данных: классом не задать.
          style={{ flexGrow: segment.count }}
        />
      ))}
    {live && segments.some((segment) => segment.key === 'running' && segment.count > 0) && (
      // Считается обычно один лист из сотен: его доля - пара пикселей, поэтому блик идёт по всей полосе.
      <span
        aria-hidden="true"
        data-testid="states-sheen"
        className="animate-process-sweep absolute inset-y-0 left-0 w-1/3 bg-linear-to-r from-transparent via-surface/60 to-transparent motion-reduce:hidden"
      />
    )}
  </div>
);
