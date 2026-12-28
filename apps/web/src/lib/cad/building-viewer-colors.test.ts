import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import { floorTones, planTones } from '@/components/projects/building3d/ModelColors';

import { floorTone, siteTokens } from './building-viewer-colors';
import type { ScenePlan } from './building-viewer-geometry';
import { floor3dTokens } from './floor3d-scene';
import { MASONRY_COLOR_TOKEN, MONOLITH_COLOR_TOKEN } from './layer-colors';
import { MONOLITH_LAYERS } from './monolith-painter';

const css = ['src/app/globals.css', '../../packages/ui/src/base.css']
  .map((path) => readFileSync(resolve(process.cwd(), path), 'utf8'))
  .join('');

describe('единая палитра здания', () => {
  it('все тона - токены, объявленные в стилях', () => {
    for (const token of Object.values(siteTokens)) expect(css).toContain(`${token}:`);
  });

  it('3D этажа красится как здание', () => {
    const floor = floor3dTokens('underground');
    expect(floor.slab).toBe(siteTokens.underground);
    expect(floor.monolith).toBe(siteTokens.monolith);
    expect(floor.masonry).toBe(siteTokens.masonry);
    expect(floor3dTokens().slab).toBe(siteTokens.slab);
  });

  it('материал на плане и в 3D одного цвета, маска КР - тоже, в обеих темах', () => {
    expect(MONOLITH_COLOR_TOKEN).toBe(siteTokens.monolith);
    expect(MASONRY_COLOR_TOKEN).toBe(siteTokens.masonry);
    const values = (name: string) => [
      ...new Set(
        [...css.matchAll(new RegExp(`${name}: (#[0-9a-f]{6});`, 'g'))].map((match) => match[1]),
      ),
    ];
    const mask = (key: string) => MONOLITH_LAYERS.find((layer) => layer.key === key);
    // На белой бумаге заливка плиты - ровно цвет плиты в 3D, он же в легенде.
    const [r = 0, g = 0, b = 0, alpha = 0] = (mask('slab')?.fill.match(/[\d.]+/g) ?? []).map(
      Number,
    );
    const onPaper = [r, g, b].map((value) => Math.round(value * alpha + 255 * (1 - alpha)));
    const hex = `#${onPaper.map((value) => value.toString(16).padStart(2, '0')).join('')}`;
    expect([hex]).toEqual(values('--site-tower'));
    expect(mask('slab')?.swatch).toBe(hex);
    expect(values('--cad-construction-slab')).toEqual([mask('slab')?.stroke]);
    // 3D не различает стены и колонны: на плане они тоже одного цвета.
    for (const key of ['wall', 'column', 'vertical']) {
      expect(values('--cad-construction-monolith')).toEqual([mask(key)?.swatch]);
      expect(values('--cad-construction-monolith-line')).toEqual([mask(key)?.stroke]);
      expect(mask(key)?.fill).toBe(mask('wall')?.fill);
    }
  });

  it('тон плиты: подземный этаж, второй корпус, первый этаж чуть ниже нуля', () => {
    expect(floorTone('1', -4200)).toBe('underground');
    expect(floorTone('2', 6300)).toBe('towerAlt');
    expect(floorTone(null, -150)).toBe('slab');
  });

  it('легенда маски КР: тон этажа, свой тон участка, вертикали и ступени; скрытых плит нет', () => {
    const level = { shell: [], holes: [], top: 0 };
    const floor = {
      tone: 'towerAlt',
      levels: [level, { ...level, tone: 'thickening' }],
      maskVerticals: [level, { ...level, probe: 'disputed' }],
      stairs: [
        { shell: [], top: 0 },
        { shell: [], top: 0, inferred: true },
      ],
    } as unknown as ScenePlan['floors'][number];
    const plan = (hideSlab: boolean) =>
      ({ floors: [{ ...floor, hideSlab }] }) as unknown as ScenePlan;
    const rest = ['monolith', 'disputed', 'step', 'stairGap'];
    expect(planTones(plan(false))).toEqual(['towerAlt', 'thickening', ...rest]);
    expect(planTones(plan(true))).toEqual(rest);
  });

  it('легенда здания - только то, что есть на модели', () => {
    const floor = {
      corps: null,
      base_z_mm: 0,
      elevation_known: true,
      walls: [{ kind: 'masonry' }, { kind: 'monolith_wall', height_pending: true }],
      windows: [],
    } as unknown as CadBuilding3dFloorRead;
    expect(floorTones([floor])).toEqual(['slab', 'masonry']);
    expect(floorTones([{ ...floor, elevation_known: false }])).toEqual([]);
  });
});
