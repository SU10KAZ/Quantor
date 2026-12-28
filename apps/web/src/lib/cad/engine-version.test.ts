import { describe, expect, it } from 'vitest';

import { engineVersionLabel, versionHint } from './engine-version';

const V19 = 'cad_monolith.v0.19';
const V20 = 'cad_monolith.v0.20';

describe('engineVersionLabel', () => {
  it('различает актуальную, устаревшую и неизвестную версию', () => {
    expect(engineVersionLabel({ built: V20, current: V20 })).toEqual({
      state: 'current',
      text: 'Расчёт актуален',
      hint: 'Посчитано версией v0.20',
    });
    expect(engineVersionLabel({ built: V19, current: V20 })).toEqual({
      state: 'stale',
      text: 'Доступен пересчёт',
      hint: 'Посчитано версией v0.19, сейчас v0.20',
    });
    expect(
      engineVersionLabel({ built: null, current: V20, builtAt: '2026-12-16T09:00:00Z' }),
    ).toEqual({
      state: 'unknown',
      text: 'Контуры от 16.12.2026',
      hint: 'Контуры от 16.12.2026. Версия расчёта неизвестна, сейчас v0.20',
    });
  });

  it('без данных ничего не додумывает', () => {
    expect(engineVersionLabel({ built: undefined, current: null })).toEqual({
      state: 'unknown',
      text: 'Версия расчёта неизвестна',
      hint: 'Версия расчёта неизвестна',
    });
    expect(engineVersionLabel({ built: null, current: V20, builtAt: 'мусор' })).toEqual({
      state: 'unknown',
      text: 'Версия расчёта неизвестна',
      hint: 'Версия расчёта неизвестна, сейчас v0.20',
    });
    expect(engineVersionLabel({ built: V20, current: null })).toEqual({
      state: 'unknown',
      text: 'Актуальность не проверена',
      hint: 'Посчитано версией v0.20, действующая версия недоступна',
    });
  });

  it('номера версий не попадают в подпись на экране', () => {
    for (const built of [V19, V20, null]) {
      expect(engineVersionLabel({ built, current: V20 }).text).not.toMatch(/v\d|движок/i);
    }
    expect(versionHint(null)).toBeUndefined();
    expect(versionHint('cad_mep.v16.6')).toBe('Версия расчёта cad_mep.v16.6');
  });
});
