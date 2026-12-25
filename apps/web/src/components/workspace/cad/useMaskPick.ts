'use client';

import { useEffect, useMemo, useRef } from 'react';

import { buildMaskPickIndex } from '@/lib/cad/mask-pick';
import { useCompact } from '@/lib/use-compact';
import type { Camera } from '@/lib/viewer/camera';
import { useWorkspaceStore } from '@/store/workspace';

import { ESC_OWNERS } from './ConstructionCard';
import type { IWorkspaceCadConstructionPicker, IWorkspaceCadMonolith } from './types';

/**
 * Выбор элемента масок щелчком (на плане или в 3D): повторный щелчок и пустое место снимают.
 * Возвращает новый выбранный id или `null`. Во время разметки замечания выбор не меняется.
 */
export const pickMask = (state: IWorkspaceCadMonolith, id: string | null): string | null => {
  if (state.review?.drawing || state.review?.draft) return null;
  const next = id && id !== state.focusId ? id : '';
  // Пустой щелчок без выбора не трогает приближенную область приёмки.
  if (!next && !state.focusId) return null;
  state.onFocusMask?.(next, true);
  return next || null;
};

interface IUseMaskPick {
  /** Блок масок листа; `null` - масок на листе нет. */
  readonly state: IWorkspaceCadMonolith | null;
  /** Маски нарисованы на плане: щелчок по плану их выбирает. */
  readonly painted: boolean;
  readonly camera: Camera;
  readonly page: { readonly width: number; readonly height: number } | null;
  readonly active: boolean;
  /** На плане рисуют, правят контур или калибруют: щелчок и Esc относятся к этому. */
  readonly blocked: boolean;
  readonly measureDraft?: () => boolean;
}

/** Общий выбор масок КР: щелчок по плану и Esc. Выбор хранится в `focusId` блока масок. */
export const useMaskPick = ({
  state,
  painted,
  camera,
  page,
  active,
  blocked,
  measureDraft,
}: IUseMaskPick): IWorkspaceCadConstructionPicker | null => {
  const compact = useCompact();
  const masks = state?.masks ?? null;
  const layers = state?.layers;
  const focusId = state?.focusId ?? '';
  const enabled = active && painted && !blocked && page !== null;
  const index = useMemo(
    () => (enabled && masks && layers ? buildMaskPickIndex(masks, layers, focusId) : null),
    [enabled, masks, layers, focusId],
  );

  const latest = useRef({ state, blocked, measureDraft });
  useEffect(() => {
    latest.current = { state, blocked, measureDraft };
  });
  const listening = active && focusId !== '';
  useEffect(() => {
    if (!listening) return undefined;
    const onKey = (event: KeyboardEvent) => {
      const current = latest.current;
      if (event.key !== 'Escape' || event.defaultPrevented || current.blocked) return;
      if (event.target instanceof Element && event.target.closest(ESC_OWNERS)) return;
      if (current.measureDraft?.() || !current.state) return;
      pickMask(current.state, null);
    };
    // Перехват: до отмены рамки замечания, пока она ещё видна в состоянии.
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [listening]);

  if (!index || index.size === 0 || !state || !page) return null;
  return {
    camera,
    page,
    index,
    onPick: (id) => {
      // На узком экране карточка элемента - в закрытой панели: выбор её открывает.
      if (pickMask(state, id) !== null && compact) useWorkspaceStore.getState().openRight();
    },
  };
};
