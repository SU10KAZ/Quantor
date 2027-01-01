import * as THREE from 'three';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { readBuildingViewerColors } from './building-viewer-colors';
import { readFloor3dRouteColors } from './floor3d-routes';

const TOKENS: Readonly<Record<string, string>> = {
  '--accent': 'light-dark(#3459dd, #9db4ff)',
  '--surface': 'light-dark(#fff, #191f2c)',
  '--cad-mep-metal': '#8a939e',
};
/** Что вычисляет браузер из `light-dark(…)` в свойстве `color`. */
const RESOLVED: Readonly<Record<string, readonly [string, string]>> = {
  'var(--accent)': ['rgb(52, 89, 221)', 'rgb(157, 180, 255)'],
  'var(--surface)': ['rgb(255, 255, 255)', 'color(srgb 0.098 0.122 0.173)'],
};

beforeEach(() => {
  vi.stubGlobal('getComputedStyle', (element: HTMLElement) => ({
    getPropertyValue: (name: string) => TOKENS[name] ?? '',
    color:
      RESOLVED[element.style.color]?.[document.documentElement.dataset.theme === 'dark' ? 1 : 0],
  }));
});
afterEach(() => {
  vi.unstubAllGlobals();
  delete document.documentElement.dataset.theme;
});

const hex = (value: string | undefined): string => new THREE.Color(value).getHexString();

describe('цвета темы для 3D', () => {
  it.each([
    ['light', '3459dd', 'ffffff'],
    ['dark', '9db4ff', '191f2c'],
  ])('тема %s: `light-dark` разобран, а не белый', (theme, accent, surface) => {
    document.documentElement.dataset.theme = theme;
    const routes = readFloor3dRouteColors();
    expect(hex(routes.accent)).toBe(accent);
    expect(hex(routes.background)).toBe(surface);
    expect(routes.metal).toBe('#8a939e');
    expect(hex(readBuildingViewerColors().accent)).toBe(accent);
  });
});
