import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import {
  assignLayerColors,
  CAD_LAYER_PALETTE_SIZE,
  LAYER_COLOR_TOKENS,
  layerColorTokens,
  MASONRY_COLOR_TOKEN,
  MONOLITH_COLOR_TOKEN,
} from './layer-colors';

describe('layerColorTokens', () => {
  it('кладка и C112 - цвет кладки, монолит - цвет монолита, при любом порядке слоёв', () => {
    expect(
      layerColorTokens(['02_МОНОЛИТ', '01_КЛАДКА_200', '01_КЛАДКА_80', 'AUX_C112_100']),
    ).toEqual([
      MONOLITH_COLOR_TOKEN,
      MASONRY_COLOR_TOKEN,
      MASONRY_COLOR_TOKEN,
      MASONRY_COLOR_TOKEN,
    ]);
  });

  it('прочие слои не берут цвета, похожие на материалы, и подряд не повторяются', () => {
    const tokens = layerColorTokens(Array.from({ length: 24 }, (_, index) => `Слой ${index}`));
    for (const token of tokens) {
      expect(['--cad-layer-1', '--cad-layer-4', '--cad-layer-9', '--cad-layer-10']).not.toContain(
        token,
      );
      expect(LAYER_COLOR_TOKENS).toContain(token);
    }
    tokens.slice(1).forEach((token, index) => expect(token).not.toBe(tokens[index]));
  });

  it('слой материала не сдвигает цвета остальных', () => {
    expect(layerColorTokens(['01_КЛАДКА', '03_ДВЕРИ', '04_ОСИ']).slice(1)).toEqual(
      layerColorTokens(['03_ДВЕРИ', '04_ОСИ']),
    );
  });
});

describe('assignLayerColors', () => {
  it('берёт значения токенов темы, пустой палитре цвета нет', () => {
    const palette = new Map(LAYER_COLOR_TOKENS.map((token) => [token, `цвет ${token}`]));
    expect(assignLayerColors(palette, ['01_КЛАДКА', '03_ДВЕРИ'])).toEqual([
      `цвет ${MASONRY_COLOR_TOKEN}`,
      'цвет --cad-layer-2',
    ]);
    expect(assignLayerColors(new Map(), ['01_КЛАДКА'])).toEqual([]);
  });
});

/** Токены в глобальном CSS обязаны быть для обеих тем и читаться на бумаге листа и на панели. */
describe('палитра в base.css', () => {
  // vitest запускается из apps/web.
  const css = readFileSync(resolve(process.cwd(), '../../packages/ui/src/base.css'), 'utf-8');

  const blockAfter = (opener: string): string => {
    const start = css.indexOf(opener);
    expect(start).toBeGreaterThanOrEqual(0);
    return css.slice(start, css.indexOf('\n}', start));
  };
  const token = (block: string, name: string): string => {
    const match = new RegExp(`${name}:\\s*(#[0-9a-fA-F]{6})\\s*;`).exec(block);
    expect(match, name).not.toBeNull();
    return match?.[1] ?? '#000000';
  };
  const channel = (value: number): number => {
    const c = value / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  const luminance = (hex: string): number => {
    const [r = 0, g = 0, b = 0] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
  };
  const contrast = (a: string, b: string): number => {
    const [x, y] = [luminance(a), luminance(b)];
    return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
  };

  const themes = [
    { name: 'светлая', block: () => blockAfter(':root {'), paper: '--canvas', panel: '--surface' },
    {
      name: 'тёмная (явная)',
      block: () => blockAfter(":root[data-theme='dark'] {"),
      paper: '--canvas',
      panel: '--surface',
    },
    {
      name: 'тёмная (системная)',
      block: () => blockAfter(":root:not([data-theme='light']) {"),
      paper: '--canvas',
      panel: '--surface',
    },
  ];

  for (const theme of themes) {
    it(`${theme.name} тема: все цвета заданы, различимы и контрастны (>= 3:1)`, () => {
      const block = theme.block();
      const colors = Array.from({ length: CAD_LAYER_PALETTE_SIZE }, (_, index) =>
        token(block, `--cad-layer-${index + 1}`).toLowerCase(),
      );
      expect(new Set(colors).size).toBe(CAD_LAYER_PALETTE_SIZE);
      // Бумага листа и панель в тёмной теме объявлены в этом же блоке; в светлой - тоже.
      const paper = token(block, theme.paper);
      const panel = token(block, theme.panel);
      const materials = ['masonry', 'monolith', 'slab'].map((name) =>
        token(block, `--cad-construction-${name}`),
      );
      for (const color of [...colors, ...materials]) {
        expect(contrast(color, paper)).toBeGreaterThanOrEqual(3);
        expect(contrast(color, panel)).toBeGreaterThanOrEqual(3);
      }
    });
  }
});
