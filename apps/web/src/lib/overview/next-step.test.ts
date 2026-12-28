import { describe, expect, it } from 'vitest';

import { documentCounts } from './document-counts';
import { nextStep, type INextStepInput } from './next-step';
import { testFloor, testFloors, testGroup, testSheet } from './test-floors';

const floorsOf = (...states: readonly Parameters<typeof testSheet>[1][]) =>
  testFloors([
    testGroup(states.map((state, index) => testFloor(index + 1, [testSheet(index, state)]))),
  ]);

const step = (patch: Partial<INextStepInput>) =>
  nextStep({
    documents: 2,
    floors: null,
    sheetsHref: '/w',
    blockedReason: 'Готовим листы',
    ...patch,
  });

describe('следующее действие', () => {
  it.each([
    ['файлов нет', { documents: 0 }, 'upload'],
    ['файлов нет, этажи ещё не пришли', { documents: 0, floors: undefined }, 'upload'],
    ['ничего не пришло', { documents: null, floors: undefined }, 'wait'],
    ['список документов не пришёл', { documents: null }, 'wait'],
    [
      'есть листы на проверку, даже при ошибках',
      { floors: floorsOf('failed', 'review', 'idle') },
      'review',
    ],
    ['проверять нечего, есть ошибки', { floors: floorsOf('failed', 'idle', 'done') }, 'errors'],
    ['остались непосчитанные', { floors: floorsOf('idle', 'running', 'done') }, 'compute'],
    ['всё считается', { floors: floorsOf('running', 'done') }, 'running'],
    ['всё принято', { floors: floorsOf('done', 'done') }, 'volumes'],
    ['расчёт листов закрыт', { floors: null }, 'open'],
    ['листов расчёта нет', { floors: testFloors([]) }, 'open'],
    ['открыть нечего', { floors: null, sheetsHref: null }, 'blocked'],
  ] as const)('%s', (_name, patch, kind) => {
    expect(step(patch).kind).toBe(kind);
  });

  it('кнопка и подпись говорят об одном листе - из next_review', () => {
    const next = testSheet(9, 'review');
    const floors = testFloors([testGroup([testFloor(1, [testSheet(1, 'review')])])], {
      next_review: next,
    });
    expect(step({ floors })).toEqual({ kind: 'review', sheet: next });
  });

  it('список ошибок - все листы с ошибкой, и без этажа тоже', () => {
    const floors = testFloors([testGroup([testFloor(1, [testSheet(1, 'failed')])])], {
      unknown_floor: [testSheet(2, 'failed'), testSheet(3, 'done')],
    });
    const found = step({ floors });
    expect(found.kind === 'errors' && found.sheets.map((sheet) => sheet.page_index)).toEqual([
      1, 2,
    ]);
  });
});

describe('счётчики по документам', () => {
  it('типовой лист считается один раз, документы не смешиваются', () => {
    const typical = testSheet(1, 'done');
    const counts = documentCounts(
      testFloors([testGroup([testFloor(1, [typical]), testFloor(2, [typical])])], {
        unknown_floor: [
          testSheet(2, 'review'),
          testSheet(1, 'failed', { document_id: 'd2', revision_id: 'r2' }),
        ],
      }),
    );
    expect(counts.get('d1')).toMatchObject({ sheets_total: 2, sheets_done: 1, sheets_review: 1 });
    expect(counts.get('d2')).toMatchObject({ sheets_total: 1, sheets_failed: 1 });
    expect(documentCounts(undefined).size).toBe(0);
  });
});
