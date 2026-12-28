import { fireEvent, render } from '@testing-library/react';
import { useEffect, type FC } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { construction } from '@/lib/cad/constructions-fixtures';
import { ToolController } from '@/lib/viewer/tool-controller';
import { useWorkspaceStore } from '@/store/workspace';

import { ConstructionCard } from './cad/ConstructionCard';
import { hasMeasureDraft, useMeasureDraftEscape } from './useMeasureDraftEscape';

const setup = (enabled = true) => {
  const tools = new ToolController('polyline');
  const onClose = vi.fn();
  /** Как 3D рядом с планом: перехват на том же окне, порядок с нашим не определён. */
  const clear3d = vi.fn();
  const listen = (event: KeyboardEvent) => {
    if (event.defaultPrevented || hasMeasureDraft(tools)) return;
    clear3d();
  };
  const Page: FC = () => {
    useEffect(() => {
      window.addEventListener('keydown', listen, true);
      return () => window.removeEventListener('keydown', listen, true);
    }, []);
    useMeasureDraftEscape(tools, enabled);
    useEffect(() => {
      window.addEventListener('keydown', late, true);
      return () => window.removeEventListener('keydown', late, true);
    }, []);
    return (
      <>
        <input aria-label="поле" />
        <ConstructionCard
          construction={construction({ id: 'a' })}
          place={null}
          doors={0}
          groupCount={1}
          saving={false}
          error={null}
          onClose={onClose}
          onSave={vi.fn()}
          onBulk={vi.fn()}
          onAccept={vi.fn()}
        />
      </>
    );
  };
  const late = (event: KeyboardEvent) => listen(event);
  const view = render(<Page />);
  return { tools, onClose, clear3d, view };
};

const esc = (target: Element | Window = document.body) =>
  fireEvent.keyDown(target, { key: 'Escape' });

describe('Esc при незаконченном обмере', () => {
  beforeEach(() => useWorkspaceStore.setState({ tool: 'pointer' }));

  it('отменяет только черновик; следующий Esc снимает выбор', () => {
    const { tools, onClose, clear3d } = setup();
    tools.send({ type: 'pointerDown', point: { x: 0.1, y: 0.1 } });
    expect(hasMeasureDraft(tools)).toBe(true);
    esc();
    expect(hasMeasureDraft(tools)).toBe(false);
    expect(tools.getState().mode).toBe('polyline');
    expect(onClose).not.toHaveBeenCalled();
    expect(clear3d).not.toHaveBeenCalled();
    esc();
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(clear3d).toHaveBeenCalled();
  });

  it('Esc в поле ввода черновик не трогает', () => {
    const { tools, view } = setup();
    tools.send({ type: 'pointerDown', point: { x: 0.1, y: 0.1 } });
    esc(view.getByLabelText('поле'));
    expect(hasMeasureDraft(tools)).toBe(true);
  });

  it('«Обмеры» закрыты: Esc работает как обычно', () => {
    const { tools, onClose } = setup(false);
    tools.send({ type: 'pointerDown', point: { x: 0.1, y: 0.1 } });
    esc();
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
