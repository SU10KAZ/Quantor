import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { useCadEditControls, useCadSideMode } from './useCadEditMode';
import type { IWorkspaceCadSideProps } from './types';

vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams() }));
vi.mock('@/lib/session', () => ({ useHasPermission: () => true }));

/** Ширина экрана меняется, как при повороте планшета. */
const stubWidth = (initial: boolean) => {
  let matches = initial;
  const listeners = new Set<() => void>();
  vi.stubGlobal('matchMedia', () => ({
    get matches() {
      return matches;
    },
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  }));
  return (next: boolean) =>
    act(() => {
      matches = next;
      for (const listener of listeners) listener();
    });
};

const SIDE = {
  state: 'none',
  view: null,
  zones: { drawing: false },
} as unknown as IWorkspaceCadSideProps;

const mount = (sideParam: string | null) =>
  renderHook(() => {
    const mode = useCadSideMode(sideParam);
    const controls = useCadEditControls({ mode, side: SIDE, shown: true, approvalPending: false });
    return { mode, controls };
  }).result;

afterEach(() => vi.unstubAllGlobals());

describe('«Правка» на узком экране', () => {
  it('ссылка на раздел правки открывает проверку, кнопки входа нет, право остаётся', () => {
    stubWidth(true);
    const result = mount('zones');
    expect(result.current.mode.editing).toBe(false);
    expect(result.current.mode.allowed).toBe(true);
    expect(result.current.controls.toggle).toBeNull();
    expect(result.current.controls.side).toMatchObject({ reader: false, viewing: true });
    expect(result.current.controls.sideTab).toBe('zones');
    act(() => result.current.controls.openPanel('mep'));
    expect(result.current.mode.editing).toBe(false);
  });

  it('начатую на широком экране правку после поворота можно закончить, войти снова - нет', () => {
    const resize = stubWidth(false);
    const result = mount('zones');
    expect(result.current.controls.toggle).not.toBeNull();
    expect(result.current.mode.editing).toBe(true);
    resize(true);
    expect(result.current.mode.editing).toBe(true);
    act(() => result.current.controls.toggle?.onToggle());
    expect(result.current.mode.editing).toBe(false);
    expect(result.current.controls.toggle).toBeNull();
  });
});
