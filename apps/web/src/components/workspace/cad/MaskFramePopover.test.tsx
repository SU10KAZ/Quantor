import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

import { Camera } from '@/lib/viewer/camera';

import { MaskFramePopover, placeFrameComment } from './MaskFramePopover';

it('помещает поле рядом с рамкой у каждого края, а при нехватке места оставляет кнопки на экране', () => {
  const card = { width: 276, height: 170 };
  const viewport = { width: 600, height: 400 };
  for (const [x, y] of [
    [0, 0],
    [545, 0],
    [0, 350],
    [545, 350],
    [270, 0],
    [270, 350],
  ] as const) {
    const position = placeFrameComment({ x, y, width: 55, height: 50 }, card, viewport);
    expect(position.x).toBeGreaterThanOrEqual(8);
    expect(position.y).toBeGreaterThanOrEqual(8);
    expect(position.x + card.width).toBeLessThanOrEqual(592);
    expect(position.y + card.height).toBeLessThanOrEqual(392);
    expect(
      position.x >= x + 55 ||
        position.x + card.width <= x ||
        position.y >= y + 50 ||
        position.y + card.height <= y,
    ).toBe(true);
  }
  expect(
    placeFrameComment({ x: -10, y: -40, width: 440, height: 820 }, card, {
      width: 292,
      height: 186,
    }),
  ).toEqual({ x: 8, y: 8 });
});

it('следует за камерой, сохраняет текст при переходе в 3D и отменяет только по команде', async () => {
  const camera = new Camera();
  const onCancel = vi.fn();
  const popover = (hidden: boolean) => (
    <MaskFramePopover
      camera={camera}
      page={{ width: 1000, height: 800 }}
      rect={[0.1, 0.2, 0.3, 0.4]}
      number={2}
      busy={false}
      error={null}
      hidden={hidden}
      onCancel={onCancel}
      onSave={vi.fn()}
    />
  );
  const { container, rerender, unmount } = render(popover(false));
  const card = screen.getByRole('dialog', { name: 'Комментарий к рамке №2' });
  Object.defineProperties(container, {
    clientWidth: { value: 1000 },
    clientHeight: { value: 800 },
  });
  Object.defineProperties(card, { offsetWidth: { value: 276 }, offsetHeight: { value: 170 } });
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Сместить край' } });
  camera.panBy(20, 40);
  await waitFor(() => expect(card.style.transform).toBe('translate(332px, 200px)'));
  camera.set({ scale: 2, offsetX: 200, offsetY: -100 });
  await waitFor(() => expect(card.style.transform).toBe('translate(112px, 220px)'));
  rerender(popover(true));
  expect(screen.queryByRole('dialog')).toBeNull();
  rerender(popover(false));
  expect(screen.getByRole('textbox')).toHaveValue('Сместить край');
  expect(onCancel).not.toHaveBeenCalled();
  fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Escape' });
  expect(onCancel).toHaveBeenCalledOnce();
  unmount();
  camera.dispose();
});
