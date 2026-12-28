'use client';

import { useEffect, useRef } from 'react';

import { useHydrated } from '@/lib/use-hydrated';
import { useWorkspaceStore } from '@/store/workspace';

/** Признак ссылки «Новое на листе»: `?new=remark`. */
export const NEW_PARAM = 'new';
export const NEW_REMARK = 'remark';

interface INewRemarkLinkInput {
  /** Значение `?new=` из адреса. */
  readonly param: string | null;
  /** Лист прочитан: раздел замечаний уже есть на панели. */
  readonly ready: boolean;
  /** Убрать признак из адреса; функция стабильна между рендерами. */
  readonly onConsumed: () => void;
}

/**
 * Ссылка «Новое на листе»: правая панель закрыта, поэтому открывается сама, один раз. Признак
 * убирается из адреса.
 */
export const useNewRemarkLink = ({ param, ready, onConsumed }: INewRemarkLinkInput): void => {
  const hydrated = useHydrated();
  const applied = useRef(false);
  useEffect(() => {
    if (param !== NEW_REMARK) {
      applied.current = false;
      return;
    }
    if (!hydrated || !ready) return;
    if (!applied.current) useWorkspaceStore.getState().openRight();
    applied.current = true;
    // Пока признак в адресе, просьба повторяется: одновременная замена адреса могла её затереть.
    onConsumed();
  }, [param, hydrated, ready, onConsumed]);
};
