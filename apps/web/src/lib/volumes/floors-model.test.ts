import { describe, expect, it } from 'vitest';

import { floorPart, projectVolumes, volumeGroup, volumeObject, volumeSource } from './fixtures';
import { addAmounts, buildingIndex, floorSections } from './floors-model';
import { placeText, volumeSections, type Amount, type BuildingIndex } from './table-model';

const value = (number: number, incomplete = false): Amount => ({
  state: 'value',
  value: number,
  incomplete,
});
const NONE: Amount = { state: 'none' };
const UNKNOWN: Amount = { state: 'unknown' };

const group = (label: string, pages: readonly number[]) => ({
  key: label,
  label,
  floors: [
    {
      floor: 1,
      label: '1 этаж',
      sheets: pages.map((page_index) => ({
        document_id: 'd',
        page_index,
        revision_id: 'r1',
        section: 'ar' as const,
        sheet_id: null,
        state: 'done' as const,
        title: null,
      })),
      sheets_done: pages.length,
      sheets_failed: 0,
      sheets_idle: 0,
      sheets_review: 0,
      sheets_running: 0,
      sheets_total: pages.length,
    },
  ],
});

const floorsOf = (
  sources: NonNullable<Parameters<typeof volumeObject>[0]>['sources'],
  buildings?: BuildingIndex,
  patch: Parameters<typeof volumeObject>[0] = {},
) =>
  floorSections(
    volumeSections(
      projectVolumes({ groups: [volumeGroup({ objects: [volumeObject({ sources, ...patch })] })] }),
      null,
      buildings,
    ),
  );

describe('сумма величин', () => {
  it('складываются только числа, нехватка видна признаком', () => {
    expect(addAmounts([])).toEqual(NONE);
    expect(addAmounts([NONE, NONE])).toEqual(NONE);
    expect(addAmounts([UNKNOWN, NONE])).toEqual(UNKNOWN);
    expect(addAmounts([value(5), value(7), NONE])).toEqual(value(12));
    expect(addAmounts([value(5), UNKNOWN])).toEqual(value(5, true));
    expect(addAmounts([value(5), value(7, true)])).toEqual(value(12, true));
  });
});

describe('корпус листа', () => {
  it('корпус один - подписи нет; лист в двух корпусах - тоже', () => {
    expect(buildingIndex([group('Корпус 1', [1])]).size).toBe(0);
    const index = buildingIndex([group('Корпус 1', [1, 3]), group('Корпус 2', [2, 3])]);
    expect([...index]).toEqual([
      ['r1:1', 'Корпус 1'],
      ['r1:2', 'Корпус 2'],
    ]);
  });
});

describe('по этажам', () => {
  it('два листа этажа: принятое и непроверенное складываются отдельно', () => {
    const floors = floorsOf([
      volumeSource({ page_index: 1, floors: [floorPart(3, 5)] }),
      volumeSource({ page_index: 2, floors: [floorPart(3, 7), floorPart(4, 7)] }),
      volumeSource({ page_index: 3, state: 'review', floors: [floorPart(3, 2)] }),
    ]);
    expect(floors.map((floor) => [floor.label, floor.lines.length])).toEqual([
      ['4 этаж', 1],
      ['3 этаж', 1],
    ]);
    expect(floors[1]?.lines[0]).toMatchObject({
      parts: { accepted: value(12), review: value(2) },
      entries: [{ amount: value(5) }, { amount: value(7) }, { amount: value(2) }],
    });
    expect(floors[0]?.lines[0]?.parts).toEqual({ accepted: value(7), review: NONE });
  });

  it('одинаковые этажи разных корпусов не смешиваются', () => {
    const floors = floorsOf(
      [
        volumeSource({ page_index: 1, floors: [floorPart(3, 5)] }),
        volumeSource({ page_index: 2, floors: [floorPart(3, 7)] }),
        volumeSource({ page_index: 9, floors: [floorPart(3, 1)] }),
        volumeSource({ page_index: 8, floors: [] }),
      ],
      buildingIndex([group('Корпус 2', [2]), group('Корпус 1', [1, 8])]),
    );
    expect(floors.map(placeText)).toEqual([
      'Корпус 1, 3 этаж',
      'Корпус 2, 3 этаж',
      '3 этаж',
      'Без этажа',
    ]);
  });

  it('старый итог: приёмка неизвестна, есть только сумма', () => {
    const [floor] = floorsOf(
      [
        volumeSource({ page_index: 1, state: null, floors: [floorPart(3, 5)] }),
        volumeSource({ page_index: 2, state: null, floors: [floorPart(3, 7)] }),
      ],
      undefined,
      { split: null },
    );
    expect(floor?.lines[0]).toMatchObject({ parts: null, total: value(12) });
  });
});
