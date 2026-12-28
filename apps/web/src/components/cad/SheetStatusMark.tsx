import type { FC } from 'react';

import { cx, type BadgeTone } from '@/components/ui';
import type { ISheetStatus } from '@/lib/sheet-status';

const FILLS: Readonly<Record<BadgeTone, string>> = {
  neutral: 'bg-fill-idle',
  accent: 'bg-accent',
  success: 'bg-fill-success',
  warning: 'bg-fill-warning',
  danger: 'bg-fill-danger',
};

interface ISheetStatusMarkProps {
  readonly status: ISheetStatus;
  /** Слова рядом нет: значок сам называет состояние подсказкой и для чтения с экрана. */
  readonly named?: boolean;
}

/** Значок состояния листа: точка, у идущего расчёта - кольцо. */
export const SheetStatusMark: FC<ISheetStatusMarkProps> = ({ status, named = false }) => (
  <span
    {...(named
      ? { role: 'img', 'aria-label': status.label, title: status.label }
      : { 'aria-hidden': true })}
    data-mark={status.mark}
    className={cx(
      'inline-block flex-none rounded-full',
      // Кольцо крупнее на толщину линии, а место занимает то же: подписи в столбце не сдвигаются.
      status.mark === 'ring'
        ? '-mx-px box-border size-[10px] border-2 border-accent'
        : cx('size-[8px]', FILLS[status.tone]),
    )}
  />
);
