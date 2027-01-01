import type { CadMonolithVolumeRead } from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import { modelHeading, modelLeads, modelView } from './first-run-model';

const volume = (id: string, over: Partial<CadMonolithVolumeRead> = {}): CadMonolithVolumeRead => ({
  revision_id: id,
  filename: `${id}.pdf`,
  source_sha256: `sha-${id}`,
  suggested: true,
  can_start: true,
  status: null,
  published_job_id: null,
  sheet_count: 0,
  ...over,
});

const ready = (id: string, over: Partial<CadMonolithVolumeRead> = {}) =>
  volume(id, { can_start: false, status: 'succeeded', published_job_id: `j-${id}`, ...over });

const freshIds = (volumes: readonly CadMonolithVolumeRead[]) =>
  modelView(volumes).fresh.map((item) => item.revision_id);

describe('modelView', () => {
  it('запускаются только предложенные тома без единого запуска', () => {
    expect(
      freshIds([
        volume('new'),
        volume('ar', { suggested: false }),
        volume('failed', { status: 'failed' }),
        volume('cancelled', { status: 'cancelled' }),
        volume('queued', { can_start: false, status: 'queued' }),
        volume('running', { can_start: false, status: 'running' }),
        volume('manual', { can_start: false, sheet_count: 3 }),
        ready('ready'),
      ]),
    ).toEqual(['new']);
  });

  it('один файл под двумя документами запускается один раз, обработанный - ни разу', () => {
    const same = { source_sha256: 's' };
    expect(freshIds([volume('a', same), volume('b', same)])).toEqual(['a']);
    expect(freshIds([volume('copy', same), ready('r', same)])).toEqual([]);
    expect(freshIds([volume('copy', same), volume('bad', { ...same, status: 'failed' })])).toEqual(
      [],
    );
  });

  it('каждый том в одном счётчике; неудачный повтор - ошибка, но модель есть', () => {
    const view = modelView([
      volume('new'),
      ready('ok'),
      ready('retry', { status: 'failed' }),
      ready('again', { status: 'running' }),
      volume('manual', { can_start: false, sheet_count: 2 }),
    ]);
    expect(view).toMatchObject({ ready: 1, running: 1, failed: 1, rest: 1, total: 5 });
    expect(view.hasModel).toBe(true);
  });
});

describe('modelHeading', () => {
  const title = (...volumes: readonly CadMonolithVolumeRead[]) =>
    modelHeading(modelView(volumes), true).title;

  it('итог не выдаётся за готовый, пока что-то идёт, упало или не собрано', () => {
    expect(title(ready('a'))).toBe('Тома КР разобраны');
    expect(title(ready('a'), volume('b', { can_start: false, status: 'running' }))).toBe(
      'Модель строится',
    );
    expect(title(ready('a'), volume('b', { status: 'failed' }))).toBe('Модель неполная');
    expect(title(ready('a'), volume('b', { can_start: false, sheet_count: 1 }))).toBe(
      'Модель неполная',
    );
  });

  it('нет файлов, нет КР, есть новые - разные подсказки', () => {
    expect(title()).toBe('Как начать');
    expect(title(volume('ar', { suggested: false }))).toBe('Тома КР не найдены');
    expect(title(volume('a'))).toBe('Можно строить модель');
    expect(title(ready('a'), volume('b'))).toBe('Есть новые тома КР');
  });
});

describe('modelLeads', () => {
  it('без права запуска новые тома главную кнопку не занимают, готовая модель - занимает', () => {
    const fresh = modelView([volume('a')]);
    expect(modelLeads(fresh, true)).toBe(true);
    expect(modelLeads(fresh, false)).toBe(false);
    expect(modelLeads(modelView([ready('a')]), false)).toBe(true);
    expect(modelLeads(null, true)).toBe(false);
  });
});
