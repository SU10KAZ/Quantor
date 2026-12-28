import type { FC } from 'react';

import { StatusBadge } from '@/components/ui';
import type { ISheetStatus } from '@/lib/sheet-status';

import { SheetStatusMark } from './SheetStatusMark';

interface ISheetStatusBadgeProps {
  readonly status: ISheetStatus;
  /** Этап идёт прямо сейчас (не ждёт очереди): кольцо крутится. */
  readonly busy?: boolean;
}

/** Состояние листа словом со значком: одинаково в шапке листа и в строках документов. */
export const SheetStatusBadge: FC<ISheetStatusBadgeProps> = ({ status, busy = false }) => (
  <StatusBadge tone={status.tone} dot={false} busy={busy}>
    {!busy && <SheetStatusMark status={status} />}
    {status.label}
  </StatusBadge>
);
