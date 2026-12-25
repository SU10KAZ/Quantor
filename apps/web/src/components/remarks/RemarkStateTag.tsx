import type { FC } from 'react';

import { StatusBadge, type BadgeTone } from '@/components/ui';
import { REMARK_STATE_LABELS, type RemarkState } from '@/lib/cad/remarks';

const TONES: Readonly<Record<RemarkState, BadgeTone>> = {
  open: 'danger',
  fixed: 'warning',
  closed: 'success',
};

export const RemarkStateTag: FC<{ state: RemarkState }> = ({ state }) => (
  <StatusBadge tone={TONES[state]}>{REMARK_STATE_LABELS[state]}</StatusBadge>
);
