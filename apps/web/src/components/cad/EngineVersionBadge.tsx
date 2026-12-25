import type { FC } from 'react';

import { StatusBadge, type BadgeTone } from '@/components/ui';
import {
  engineVersionLabel,
  type IEngineVersionInput,
  type IEngineVersionLabel,
} from '@/lib/cad/engine-version';

const TONES: Readonly<Record<IEngineVersionLabel['state'], BadgeTone>> = {
  current: 'success',
  stale: 'warning',
  unknown: 'neutral',
};

/** На какой версии движка построены обводки и совпадает ли она с действующей. */
export const EngineVersionBadge: FC<IEngineVersionInput> = (props) => {
  const { state, text } = engineVersionLabel(props);
  return (
    <StatusBadge tone={TONES[state]} dot={false} wrap>
      {text}
    </StatusBadge>
  );
};
