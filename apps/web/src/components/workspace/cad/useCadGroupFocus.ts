'use client';

import { useEffect, useRef } from 'react';

import { useWorkspaceStore } from '@/store/workspace';

import { useRightHidden } from '../useRightHidden';

/**
 * `?group=` из адреса: применить один раз на значение, когда конструкции листа загружены. Сначала
 * раскрывается правая панель: область листа сузится, и вписывать группу надо уже в неё.
 */
export const useCadGroupFocus = (
  focusKey: string | null,
  ready: boolean,
  apply: (key: string) => void,
): void => {
  const rightHidden = useRightHidden();
  const applied = useRef<string | null>(null);
  useEffect(() => {
    if (focusKey === null || !ready || applied.current === focusKey) return;
    if (rightHidden) {
      useWorkspaceStore.getState().openRight();
      return;
    }
    applied.current = focusKey;
    apply(focusKey);
  });
};
