import { describe, expect, it } from 'vitest';

import { engineVersionLabel } from './engine-version';

const V19 = 'cad_monolith.v0.19';
const V20 = 'cad_monolith.v0.20';

describe('engineVersionLabel', () => {
  it('различает актуальную, устаревшую и неизвестную версию', () => {
    expect(engineVersionLabel({ built: V20, current: V20 })).toEqual({
      state: 'current',
      text: 'Движок v0.20 · актуально',
    });
    expect(engineVersionLabel({ built: V19, current: V20 })).toEqual({
      state: 'stale',
      text: 'Движок v0.19 · устарело, сейчас v0.20',
    });
    expect(
      engineVersionLabel({ built: null, current: V20, builtAt: '2026-12-16T09:00:00Z' }),
    ).toEqual({
      state: 'unknown',
      text: 'Версия неизвестна · маски от 16.12.2026, сейчас v0.20',
    });
  });

  it('без данных ничего не додумывает', () => {
    expect(engineVersionLabel({ built: undefined, current: null }).text).toBe('Версия неизвестна');
    expect(engineVersionLabel({ built: null, current: V20, builtAt: 'мусор' }).text).toBe(
      'Версия неизвестна · сейчас v0.20',
    );
    expect(engineVersionLabel({ built: V20, current: null })).toEqual({
      state: 'unknown',
      text: 'Движок v0.20 · действующая версия недоступна',
    });
  });
});
