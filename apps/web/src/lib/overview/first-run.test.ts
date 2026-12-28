import type { CadFirstRunDocumentRead, CadFirstRunRead } from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import {
  documentAction,
  documentPlans,
  firstRunAction,
  firstRunHeading,
  firstRunSteps,
  isFirstRun,
} from './first-run';
import { testFirstRun, testRunDocument } from './test-first-run';

const run = (
  documents: readonly Partial<CadFirstRunDocumentRead>[],
  root: Partial<CadFirstRunRead> = {},
): CadFirstRunRead =>
  testFirstRun(
    documents.map((document) => testRunDocument(document)),
    root,
  );

const RIGHTS = { canReview: true, canUpload: true };

describe('isFirstRun', () => {
  it('нет построенных листов и есть что считать', () => {
    expect(isFirstRun(run([{ state: 'idle', plans_total: 3, plans_idle: 3 }]))).toBe(true);
    expect(isFirstRun(run([{ state: 'plans_unknown' }]))).toBe(true);
  });
  it('часть готова, остальное считается - экран остаётся до конца расчёта', () => {
    const counting = run([{ state: 'review' }, { state: 'running' }], { plans_built: 2 });
    expect(isFirstRun(counting)).toBe(true);
    expect(isFirstRun(run([{ state: 'review' }], { plans_built: 2 }))).toBe(false);
  });
  it('принят хоть один лист, нет файлов или планов - обычная сводка', () => {
    expect(isFirstRun(run([{ state: 'running' }], { plans_built: 1, plans_done: 1 }))).toBe(false);
    expect(isFirstRun(run([]))).toBe(false);
    expect(isFirstRun(run([{ state: 'no_plans' }, { state: 'excluded' }]))).toBe(false);
  });
});

describe('firstRunHeading', () => {
  it('«Считаем» - только когда листы считаются, даже при включённом автозапуске', () => {
    const idle = run([{ state: 'idle' }], { auto_start: true, plans_total: 2, plans_idle: 2 });
    expect(firstRunHeading(idle).title).toBe('Планы найдены');
    const counting = run([{ state: 'running' }], { plans_running: 1 });
    expect(firstRunHeading(counting).title).toBe('Считаем листы');
  });
  it.each([
    ['reading', 'Читаем файлы'],
    ['finding_plans', 'Ищем планы'],
    ['plans_unknown', 'Файлы загружены'],
    ['needs_scale', 'Нужен масштаб'],
    ['failed', 'Листы не посчитались'],
    ['file_failed', 'Листы не посчитались'],
  ] as const)('%s: %s', (state, title) => {
    expect(firstRunHeading(run([{ state }])).title).toBe(title);
  });
});

describe('firstRunSteps', () => {
  it('шаг берётся с сервера, числа - из ответа', () => {
    const steps = firstRunSteps(
      run([{ state: 'running' }], {
        step: 'contours',
        documents_total: 4,
        documents_ready: 4,
        pages_total: 212,
        plans_total: 28,
        plans_built: 18,
      }),
    );
    expect(steps.map(({ status }) => status)).toEqual(['done', 'done', 'current', 'next']);
    expect(steps.map(({ note }) => note)).toEqual([
      '4 документа',
      '28 листов из 212',
      '18 из 28 листов',
      'Принять или исправить',
    ]);
  });
  it('планы ещё не искали - прочерк, а не ноль', () => {
    const steps = firstRunSteps(run([{ state: 'plans_unknown' }], { step: 'plans' }));
    expect(steps[1]?.note).toBe('Ещё не искали');
    expect(steps[2]?.note).toBe('—');
  });
});

describe('строка документа', () => {
  it('неизвестное число планов - прочерк, настоящее - словами', () => {
    expect(documentPlans(testRunDocument({ state: 'reading' }))).toBe('—');
    expect(documentPlans(testRunDocument({ state: 'idle', plans_total: 5 }))).toBe('5 планов');
    expect(documentPlans(testRunDocument({ state: 'no_plans' }))).toBe('');
  });
  it('действие - по состоянию', () => {
    expect(documentAction(testRunDocument({ state: 'running' }))).toBeNull();
    expect(documentAction(testRunDocument({ state: 'failed' }))?.label).toBe('Что случилось');
    expect(documentAction(testRunDocument({ state: 'needs_rerun' }))?.label).toBe(
      'Посчитать заново',
    );
  });
});

describe('firstRunAction', () => {
  it('готовые листы важнее запуска', () => {
    const mixed = run([{ state: 'review' }, { state: 'idle', document_id: 'd2' }], {
      plans_review: 2,
    });
    expect(firstRunAction(mixed, RIGHTS)).toEqual({ kind: 'review' });
    expect(firstRunAction(mixed, { ...RIGHTS, canReview: false })).toEqual({
      kind: 'compute',
      documentId: 'd2',
    });
  });
  it('сначала поиск планов, потом расчёт; без права - ничего', () => {
    const both = run([{ state: 'idle' }, { state: 'plans_unknown' }]);
    expect(firstRunAction(both, RIGHTS)).toEqual({ kind: 'find-plans' });
    expect(firstRunAction(both, { ...RIGHTS, canUpload: false })).toBeNull();
    const searching = run([{ state: 'finding_plans' }, { state: 'idle' }]);
    expect(firstRunAction(searching, RIGHTS)).toBeNull();
  });
});
