import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ICadEditControls, ICadSideMode } from '@/components/workspace/cad/useCadEditMode';
import { useWorkspaceStore } from '@/store/workspace';

import { useSheetPanel } from './useSheetPanel';

const setup = (reason: string | null = null, controls: Partial<ICadEditControls> = {}) => {
  const openPanel = vi.fn();
  const onCancelMarking = vi.fn();
  const onLeaveMeasuring = vi.fn();
  const hook = renderHook(
    (props: { reason: string | null }) =>
      useSheetPanel({
        mode: { setState: vi.fn() } as unknown as ICadSideMode,
        controls: { editing: false, toggle: null, openPanel, ...controls } as ICadEditControls,
        mask: null,
        reason: props.reason,
        onCancelMarking,
        onLeaveMeasuring,
      }),
    { initialProps: { reason } },
  );
  return { ...hook, openPanel, onCancelMarking, onLeaveMeasuring };
};
const collapsed = () => useWorkspaceStore.getState().rightCollapsed;

beforeEach(() => {
  useWorkspaceStore.setState({ rightCollapsed: true, compactPane: null });
});

describe('правая панель листа', () => {
  it('открывается разделом и закрывается; вместе с ней уходит отметка участка', () => {
    const { result, openPanel, onCancelMarking, onLeaveMeasuring } = setup();
    act(() => result.current.open('mep'));
    expect(openPanel).toHaveBeenCalledWith('mep');
    expect(onLeaveMeasuring).toHaveBeenCalledTimes(1);
    expect(collapsed()).toBe(false);
    act(() => result.current.close());
    expect(onCancelMarking).toHaveBeenCalledTimes(1);
    expect(collapsed()).toBe(true);
  });

  it('открылась сама - сама и закроется, когда причина прошла', () => {
    const { rerender } = setup('сверка этажа');
    expect(collapsed()).toBe(false);
    rerender({ reason: null });
    expect(collapsed()).toBe(true);
  });

  it('открытую человеком не закрывает', () => {
    const { result, rerender } = setup();
    act(() => result.current.show());
    rerender({ reason: 'измерение' });
    rerender({ reason: null });
    expect(collapsed()).toBe(false);
  });

  it('в правке крестик заканчивает её, а пока на листе чертят - только прячет панель', () => {
    const onToggle = vi.fn();
    const toggle = (block: string | null) =>
      ({ block, onToggle }) as unknown as ICadEditControls['toggle'];
    const free = setup(null, { editing: true, toggle: toggle(null) });
    act(() => free.result.current.show());
    act(() => free.result.current.close());
    expect(onToggle).toHaveBeenCalledTimes(1);
    expect(collapsed()).toBe(false);

    const busy = setup(null, { editing: true, toggle: toggle('Сначала закончите зону') });
    act(() => busy.result.current.close());
    expect(onToggle).toHaveBeenCalledTimes(1);
    expect(collapsed()).toBe(true);
  });
});
