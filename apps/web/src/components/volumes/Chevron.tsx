import type { FC } from 'react';

import { cx } from '@/components/ui';
import { IconChevronRight } from '@/components/ui/icons';

/** Стрелка раскрытия: вправо - закрыто, вниз - открыто. */
export const Chevron: FC<{ readonly open: boolean }> = ({ open }) => (
  <IconChevronRight
    width={16}
    height={16}
    className={cx(
      'flex-none text-muted transition-transform duration-[var(--dur-fast)] motion-reduce:transition-none',
      open && 'rotate-90',
    )}
  />
);
