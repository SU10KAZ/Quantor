import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { usePortions } from './usePortions';

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

describe('порции значения', () => {
  it('при загрузке новое значение приходит по таймеру, после неё - сразу', () => {
    const { result, rerender } = renderHook(
      ({ value, loading }) => usePortions(value, loading, 1000),
      { initialProps: { value: 0, loading: true } },
    );
    rerender({ value: 1, loading: true });
    rerender({ value: 2, loading: true });
    expect(result.current).toBe(0);
    act(() => void vi.advanceTimersByTime(1000));
    expect(result.current).toBe(2);
    rerender({ value: 3, loading: true });
    expect(result.current).toBe(2);
    rerender({ value: 3, loading: false });
    expect(result.current).toBe(3);
  });

  it('без загрузки значение не задерживается', () => {
    const { result, rerender } = renderHook(({ value }) => usePortions(value, false), {
      initialProps: { value: 'a' },
    });
    rerender({ value: 'b' });
    expect(result.current).toBe('b');
  });
});
