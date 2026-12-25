import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { diagnostics } from '@/components/cad/viewer/fixtures';

import type { CanvasMode, IWorkspaceCadBarProps } from './types';
import { WorkspaceCadBar } from './WorkspaceCadBar';

const mount = (mode: CanvasMode, onModeChange = vi.fn()) => {
  const props: IWorkspaceCadBarProps = {
    diagnostics: diagnostics(),
    views: [1],
    view: 1,
    onViewChange: vi.fn(),
    onFit: vi.fn(),
    notices: [],
    loading: false,
    floor3d: { mode, onModeChange },
  };
  render(<WorkspaceCadBar {...props} />);
  return { props, onModeChange };
};

const segment = (name: string) => screen.getByRole('button', { name });

describe('переключатель «План | Рядом | 3D»', () => {
  it('показывает выбранный режим; «Вписать» плана есть, пока план виден', () => {
    mount('plan');
    expect(segment('План')).toHaveAttribute('aria-pressed', 'true');
    expect(segment('Рядом')).toHaveAttribute('aria-pressed', 'false');
    expect(segment('Вписать')).toBeInTheDocument();
  });

  it('«Рядом»: план виден, «Вписать» на месте', () => {
    mount('split');
    expect(segment('Рядом')).toHaveAttribute('aria-pressed', 'true');
    expect(segment('Вписать')).toBeInTheDocument();
  });

  it('в 3D «Вписать» плана скрыта', () => {
    mount('3d');
    expect(segment('3D')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByRole('button', { name: 'Вписать' })).toBeNull();
  });

  it.each([
    ['План', 'plan'],
    ['Рядом', 'split'],
    ['3D', '3d'],
  ] as const)('«%s» отдаёт режим', (name, mode) => {
    const { onModeChange } = mount(mode === 'plan' ? '3d' : 'plan');
    fireEvent.click(segment(name));
    expect(onModeChange).toHaveBeenCalledWith(mode);
  });

  it('без floor3d переключателя нет', () => {
    render(
      <WorkspaceCadBar
        diagnostics={diagnostics()}
        views={[1]}
        view={1}
        onViewChange={vi.fn()}
        onFit={vi.fn()}
        notices={[]}
        loading={false}
      />,
    );
    expect(screen.queryByRole('group', { name: 'Режим холста' })).toBeNull();
  });
});
