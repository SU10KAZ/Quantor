import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { useSheetKeys } from './useSheetKeys';

const mount = () => {
  const onStep = vi.fn();
  const Probe = () => {
    useSheetKeys(onStep);
    return (
      <>
        <input aria-label="поле" />
        <div role="radiogroup">
          <button type="button">переключатель</button>
        </div>
        <aside>
          <button type="button">в панели</button>
        </aside>
        <div data-testid="scene-pane">
          <button type="button">3D</button>
        </div>
      </>
    );
  };
  render(<Probe />);
  return onStep;
};

afterEach(cleanup);

describe('листы с клавиатуры', () => {
  it.each([
    ['ArrowLeft', -1],
    ['ArrowRight', 1],
    ['PageUp', -1],
    ['PageDown', 1],
  ])('%s', (key, step) => {
    const onStep = mount();
    fireEvent.keyDown(document.body, { key });
    expect(onStep).toHaveBeenCalledExactlyOnceWith(step);
  });

  it('с модификатором, в поле, переключателе и 3D стрелки заняты своим', () => {
    const onStep = mount();
    fireEvent.keyDown(document.body, { key: 'ArrowRight', altKey: true });
    fireEvent.keyDown(document.body, { key: 'ArrowUp' });
    fireEvent.keyDown(screen.getByLabelText('поле'), { key: 'ArrowRight' });
    fireEvent.keyDown(screen.getByText('переключатель'), { key: 'ArrowRight' });
    fireEvent.keyDown(screen.getByText('3D'), { key: 'ArrowRight' });
    expect(onStep).not.toHaveBeenCalled();
  });

  it('в панели PageDown её прокручивает, а стрелка листает', () => {
    const onStep = mount();
    const inside = screen.getByText('в панели');
    fireEvent.keyDown(inside, { key: 'PageDown' });
    expect(onStep).not.toHaveBeenCalled();
    fireEvent.keyDown(inside, { key: 'ArrowRight' });
    expect(onStep).toHaveBeenCalledWith(1);
  });

  it('открыто окно с вопросом: лист под ним не листается', () => {
    const onStep = mount();
    render(<div role="dialog">Закончить без сохранения?</div>);
    fireEvent.keyDown(document.body, { key: 'ArrowRight' });
    expect(onStep).not.toHaveBeenCalled();
  });
});
