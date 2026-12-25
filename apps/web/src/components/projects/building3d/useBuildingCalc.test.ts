import type { TenderCalcViewRead } from '@quantor/api-client';
import { replaceEqualDeep } from '@tanstack/react-query';
import { describe, expect, it } from 'vitest';

import { element, polyline } from '@/lib/tender/fixtures';

import { combineGeometry } from './useBuildingCalc';

const view = (id: string): { data: TenderCalcViewRead; isError: boolean } => ({
  data: {
    base_stale: false,
    polylines: [polyline({ id })],
    elements: [element({ id })],
  } as unknown as TenderCalcViewRead,
  isError: false,
});

describe('свод геометрии расчётов', () => {
  it('снятый расчёт не меняет объекты соседей: их геометрия не строится заново', () => {
    const [a, b, c] = [view('a'), view('b'), view('c')];
    const before = combineGeometry(['a', 'b', 'c'], [a, b, c]);
    const after = replaceEqualDeep(before, combineGeometry(['b', 'c'], [b, c]));
    expect(Object.keys(after.data)).toEqual(['b', 'c']);
    expect(after.data.b).toBe(b.data);
    expect(after.data.c?.polylines).toBe(c.data.polylines);
  });

  it('незагруженный вид и сбой видны по своему ключу', () => {
    const state = combineGeometry(['a', 'b'], [view('a'), { data: undefined, isError: true }]);
    expect(state.data.b).toBeUndefined();
    expect(state.failed).toEqual({ a: false, b: true });
  });
});
