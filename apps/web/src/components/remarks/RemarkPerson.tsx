import type { FC } from 'react';

import { accountInitials } from '@/components/shell/AccountMenu';

/** Кружок с инициалами; полное имя - подсказкой и для чтения с экрана. */
export const RemarkPerson: FC<{ readonly name: string }> = ({ name }) => (
  <span
    role="img"
    aria-label={name}
    title={name}
    className="grid size-[26px] flex-none place-items-center rounded-full bg-accent-soft text-micro font-semibold text-accent"
  >
    {accountInitials(name)}
  </span>
);
