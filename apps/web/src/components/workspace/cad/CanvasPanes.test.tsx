import { render, screen } from '@testing-library/react';
import { useEffect } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { CanvasPanes } from './CanvasPanes';

const mounted = vi.fn();
const Plan = () => {
  useEffect(() => {
    mounted();
  }, []);
  return <p>план</p>;
};

describe('CanvasPanes', () => {
  it('смена режима не размонтирует план: растр и камера живут дальше', () => {
    const ui = (scene: string | null, beside: boolean) => (
      <CanvasPanes beside={beside} scene={scene}>
        <Plan />
      </CanvasPanes>
    );
    const { rerender } = render(ui(null, false));
    rerender(ui('3D', true));
    expect(screen.getByTestId('plan-pane')).toHaveClass('flex-1');
    expect(screen.getByTestId('scene-pane')).toHaveClass('flex-1');
    rerender(ui('3D', false));
    expect(screen.getByTestId('scene-pane')).toHaveClass('absolute');
    rerender(ui(null, false));
    expect(mounted).toHaveBeenCalledTimes(1);
  });

  it('без 3D план занимает всю область, даже если выбрано «Рядом»', () => {
    render(
      <CanvasPanes beside scene={null}>
        <Plan />
      </CanvasPanes>,
    );
    expect(screen.getByTestId('plan-pane')).toHaveClass('absolute');
    expect(screen.queryByTestId('scene-pane')).toBeNull();
  });

  it('полоса и карточка - на плане; 3D закрыло план - поверх 3D; карточка «Рядом» - под 3D', () => {
    const ui = (scene: string | null, beside: boolean) => (
      <CanvasPanes
        beside={beside}
        scene={scene}
        overlay={<p>полоса</p>}
        sceneTools={<p>источник</p>}
        sceneFooter={<p>карточка</p>}
      >
        <Plan />
      </CanvasPanes>
    );
    const plan = () => screen.getByTestId('plan-pane');
    const { rerender } = render(ui(null, false));
    expect(plan()).toHaveTextContent('полоса');
    expect(screen.queryByText('источник')).toBeNull();

    rerender(ui('3D', true));
    expect(plan()).toHaveTextContent('полоса');
    expect(screen.getByTestId('scene-pane')).toHaveTextContent('источник3Dкарточка');

    rerender(ui('3D', false));
    expect(plan()).not.toHaveTextContent('полоса');
    expect(screen.getByTestId('scene-pane')).toHaveTextContent('источник3Dполоса');
  });
});
