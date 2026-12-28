import { renderHook } from '@testing-library/react';
import { expect, it } from 'vitest';

import { Camera } from '@/lib/viewer/camera';
import { isWholeSheetVisible } from '@/lib/viewer/reframe';

import { useSheetRefit } from './useSheetRefit';

const PAGE = { width: 1190, height: 842 };
const WIDE = { width: 1200, height: 790 };
const NARROW = { width: 900, height: 790 };

const setup = (compact = false) => {
  const camera = new Camera();
  camera.fitPage(PAGE, WIDE);
  let size = WIDE;
  const view = renderHook(
    ({ panelHidden }: { panelHidden: boolean }) =>
      useSheetRefit({ camera, page: PAGE, viewport: () => size, panelHidden, compact }),
    { initialProps: { panelHidden: true } },
  );
  const toggle = (panelHidden: boolean) => {
    size = panelHidden ? WIDE : NARROW;
    view.rerender({ panelHidden });
  };
  return { camera, toggle };
};

it('панель открылась - вписанный лист виден целиком, закрылась - снова во всю ширину', () => {
  const { camera, toggle } = setup();
  const full = camera.getState().scale;

  toggle(false);
  expect(isWholeSheetVisible(camera, PAGE, NARROW)).toBe(true);
  expect(camera.getState().scale).toBeLessThan(full);

  toggle(true);
  expect(camera.getState().scale).toBeCloseTo(full);
});

it('приближенный участок открытая панель не сдвигает', () => {
  const { camera, toggle } = setup();
  camera.zoomIn(WIDE);
  camera.zoomIn(WIDE);
  const before = camera.getState();

  toggle(false);

  expect(camera.getState()).toEqual(before);
});

it('на узком экране панель лежит поверх чертежа и вид не трогает', () => {
  const { camera, toggle } = setup(true);
  const before = camera.getState();

  toggle(false);

  expect(camera.getState()).toEqual(before);
});
