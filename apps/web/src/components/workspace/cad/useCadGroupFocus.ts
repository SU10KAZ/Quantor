'use client';

import { useEffect, useRef } from 'react';

import { useWorkspaceStore } from '@/store/workspace';

/**
 * `?group=` из адреса: применить один раз на значение, когда конструкции листа загружены. Сначала
 * раскрывается правая панель: область листа сузится, и вписывать группу надо уже в неё.
 */
export const useCadGroupFocus = (
  focusKey: string | null,
  ready: boolean,
  apply: (key: string) => void,
): void => {
  const rightCollapsed = useWorkspaceStore((state) => state.rightCollapsed);
  const applied = useRef<string | null>(null);
  useEffect(() => {
    if (focusKey === null || !ready || applied.current === focusKey) return;
    if (rightCollapsed) {
      useWorkspaceStore.setState({ rightCollapsed: false });
      return;
    }
    applied.current = focusKey;
    apply(focusKey);
  });
};
