import { describe, expect, it } from 'vitest';

import type { IBuildingCalcSelection } from './building-calc-layer';
import { neighboursOf } from './calc-near';
import { layer, polyline } from './fixtures';

const at = (id: string, patch: Partial<IBuildingCalcSelection> = {}): IBuildingCalcSelection => ({
  floorKey: 'f',
  calcId: 'c1',
  kind: 'polyline',
  id,
  joint: null,
  ...patch,
});

const items = [
  {
    floorKey: 'f',
    layer: layer({
      polylines: [
        polyline({
          id: 'Л1',
          kind: 'tray',
          contents: [{ product: 'cable', count: 2, mark: 'К4.РП1-3' }],
        }),
        polyline({ id: 'К4.РП1-3~2', kind: 'cable' }),
        polyline({ id: 'К4.РП1-4', kind: 'cable' }),
      ],
    }),
  },
];

describe('«Рядом»', () => {
  it('пучок под щелчком без самой линии; переход сохраняет соседей', () => {
    const bundle = [at('К4.РП1-4'), at('К4.РП1-3~2'), at('Л1'), at('К4.РП1-4~2')];
    const found = neighboursOf(items, at('К4.РП1-4', { bundle }));
    expect(found.map((item) => item.label)).toEqual(['К4.РП1-3', 'Лоток Л1']);
    const [first] = found;
    if (!first) throw new Error('нет соседа');
    expect(neighboursOf(items, first.selection).map((item) => item.label)).toEqual([
      'К4.РП1-4',
      'Лоток Л1',
    ]);
  });

  it('у лотка - его кабели по номеру из содержимого', () => {
    expect(neighboursOf(items, at('Л1')).map((item) => item.label)).toEqual(['К4.РП1-3']);
  });

  it('содержимое - кусок своего этажа типового листа', () => {
    const typical = [
      {
        floorKey: 'f',
        floor: '2',
        layer: layer({
          polylines: [
            polyline({
              id: 'Л1',
              kind: 'tray',
              contents: [{ product: 'c', count: 1, mark: 'К-1' }],
            }),
            polyline({ id: 'К-1^4', kind: 'cable', floors: ['4'] }),
            polyline({ id: 'К-1^2', kind: 'cable', floors: ['2'] }),
          ],
        }),
      },
    ];
    expect(neighboursOf(typical, at('Л1')).map((item) => item.selection.id)).toEqual(['К-1^2']);
  });

  it('сосед выключенного расчёта не предлагается', () => {
    const bundle = [at('К4.РП1-4'), at('B', { calcId: 'c2' })];
    expect(neighboursOf(items, at('К4.РП1-4', { bundle }))).toEqual([]);
  });
});
