'use client';

import { useCompact } from '@/lib/use-compact';
import { useWorkspaceStore } from '@/store/workspace';

/** Правой панели не видно: свёрнута на десктопе или не открыта на узком экране. */
export const useRightHidden = (): boolean => {
  const compact = useCompact();
  const collapsed = useWorkspaceStore((state) => state.rightCollapsed);
  const pane = useWorkspaceStore((state) => state.compactPane);
  return compact ? pane !== 'right' : collapsed;
};
