import { describe, expect, it } from 'vitest';

import { element, layer, polyline, product } from './fixtures';
import { elementOf, polylineOf, tenderFloor3dInput, type ITenderPlacement } from './floor3d';
import { sourceOf } from './geometry';
import { polylineProducts, productIndex } from './products';

const SOURCE = sourceOf(layer());
const TURNED: ITenderPlacement = { offsetMm: [0, 0], rotationDeg: 90 };

const tray = product();
const cable = product({ key: 'cable', form: 'cable', title: 'Кабель 3×2,5', od_mm: 12 });
const tee = product({ key: 'tee', form: 'tee', title: 'Тройник лотка' });
const INDEX = productIndex([tray, cable, tee]);

const line = polyline({
  kind: 'tray',
  product: 'tray',
  cover: 'none-such',
  clip: 'none-such',
  contents: [
    { product: 'cable', count: 3, mark: 'Гр.1' },
    { product: 'none-such', count: 1 },
  ],
  joints: [
    { at: 1, product: 'tee' },
    { at: 0, product: 'none-such' },
  ],
  clip_step_mm: 500,
  up: [1000, 0, 0],
});

describe('раскрытие изделий', () => {
  it('ключи заменяются объектами справочника', () => {
    const converted = polylineOf(line, SOURCE, { offsetMm: [0, 0], rotationDeg: 0 }, INDEX);
    expect(converted.product).toBe(tray);
    expect(converted.contents).toEqual([{ product: cable, count: 3, mark: 'Гр.1' }]);
    expect(converted.joints).toEqual([{ at: 1, product: tee }]);
    expect(converted.clip_step_mm).toBe(500);
    expect(converted.tender?.products?.product).toBe(tray);
  });

  it('неизвестный ключ и расчёт без справочника - изделия нет, без ошибки', () => {
    expect(polylineProducts(line, INDEX).cover).toBeNull();
    const bare = polylineProducts(line, productIndex(undefined));
    expect(bare).toEqual({ product: null, cover: null, clip: null, contents: [], joints: [] });
    const old = polylineOf(polyline(), SOURCE, TURNED);
    expect([old.product, old.up]).toEqual([null, null]);
  });

  it('`up` поворачивается вместе с этажом', () => {
    const converted = polylineOf(line, SOURCE, TURNED, INDEX);
    expect(converted.up?.[0]).toBeCloseTo(0);
    expect(converted.up?.[1]).toBeCloseTo(1000);
  });

  it('крепление: ось повёрнута, длина планки и поворот корпуса не меняются', () => {
    const support = element({ type: 'support', w_mm: 400, length_mm: null, product: 'tray' });
    for (const rotationDeg of [90, 20]) {
      const converted = elementOf(support, SOURCE, { offsetMm: [0, 0], rotationDeg }, INDEX);
      expect([converted.w_mm, converted.length_mm, converted.rotation_deg]).toEqual([400, null, 0]);
      expect(converted.axis[1]).toBeCloseTo(1000 * Math.sin((rotationDeg * Math.PI) / 180));
      expect(converted.product).toBe(tray);
    }
  });

  it('вход построителей берёт справочник своего слоя', () => {
    const input = tenderFloor3dInput([layer({ polylines: [line], products: [tray] })]);
    expect(input.polylines[0]?.product).toBe(tray);
  });
});
