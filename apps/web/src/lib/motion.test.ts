import { beforeEach, describe, expect, it, vi } from 'vitest';

import { applyMotionChoice, prefersReducedMotion, readMotionChoice } from './motion';

const system = (reduce: boolean) =>
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: reduce && query.includes('prefers-reduced-motion'),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));

describe('движение интерфейса', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    localStorage.clear();
    document.documentElement.removeAttribute('data-motion');
  });

  it('без выбора в портале решает система', () => {
    system(true);
    expect(readMotionChoice()).toBe('system');
    expect(prefersReducedMotion()).toBe(true);
    system(false);
    expect(prefersReducedMotion()).toBe(false);
  });

  it('«Включена» сильнее системы и переживает перезагрузку, «Как в системе» выбор снимает', () => {
    system(true);
    applyMotionChoice('on');
    expect(document.documentElement).toHaveAttribute('data-motion', 'full');
    expect(prefersReducedMotion()).toBe(false);
    expect(readMotionChoice()).toBe('on');
    applyMotionChoice('system');
    expect(prefersReducedMotion()).toBe(true);
    expect(localStorage.getItem('quantor-motion')).toBeNull();
  });

  it('хранилище закрыто - выбор держится до перезагрузки', () => {
    system(true);
    const closed = () => {
      throw new Error('закрыто');
    };
    vi.stubGlobal('localStorage', { getItem: closed, setItem: closed, removeItem: closed });
    applyMotionChoice('on');
    expect(readMotionChoice()).toBe('on');
    expect(prefersReducedMotion()).toBe(false);
    applyMotionChoice('system');
    expect(readMotionChoice()).toBe('system');
  });

  it('«Выключена» гасит движение и там, где система его разрешает', () => {
    system(false);
    applyMotionChoice('off');
    expect(document.documentElement).toHaveAttribute('data-motion', 'reduce');
    expect(prefersReducedMotion()).toBe(true);
  });
});
