import { act, fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { WorkspaceShell } from '@/components/workspace/WorkspaceShell';
import { useCaptureOnPlan } from '@/components/workspace/useCaptureOnPlan';
import { useWorkspaceStore } from '@/store/workspace';

/** Узкий экран: `matches` меняется, как при повороте планшета. */
const stubWidth = (initial: boolean) => {
  let matches = initial;
  const listeners = new Set<() => void>();
  vi.stubGlobal('matchMedia', () => ({
    get matches() {
      return matches;
    },
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  }));
  return (next: boolean) =>
    act(() => {
      matches = next;
      for (const listener of listeners) listener();
    });
};

const shell = (header: ReactNode = 'шапка') => (
  <WorkspaceShell
    header={header}
    leftTitle="Листы, 12"
    left={<p>список листов</p>}
    center={<input aria-label="чертёж" />}
    rightTitle="Исправить лист"
    right={<p>свойства</p>}
    onCloseRight={() => useWorkspaceStore.getState().closeRight()}
  />
);

const state = () => useWorkspaceStore.getState();

afterEach(() => {
  vi.unstubAllGlobals();
  useWorkspaceStore.setState({ compactPane: null, leftCollapsed: false, rightCollapsed: true });
});

describe('рабочая область на узком экране', () => {
  it('панели закрыты, открывается одна из них, разделителей нет', () => {
    stubWidth(true);
    render(shell());
    const left = screen.getByLabelText('Список листов');
    const right = screen.getByLabelText('Панель листа');
    expect(left).toHaveClass('hidden');
    expect(right).toHaveClass('hidden');
    expect(screen.queryAllByRole('separator')).toHaveLength(0);

    act(() => state().openRight());
    expect(right).not.toHaveClass('hidden');
    expect(left).toHaveClass('hidden');
    act(() => screen.getByRole('button', { name: 'Закрыть: Панель листа' }).click());
    expect(right).toHaveClass('hidden');
  });

  it('свёрнутая на десктопе панель на узком экране открывается целиком', () => {
    stubWidth(true);
    useWorkspaceStore.setState({ rightCollapsed: true, compactPane: 'right' });
    render(shell());
    expect(screen.getByLabelText('Панель листа')).not.toHaveClass('hidden');
  });

  it('поворот экрана не пересоздаёт чертёж', () => {
    const resize = stubWidth(true);
    render(shell());
    const drawing = screen.getByLabelText('чертёж');
    resize(false);
    expect(screen.getByLabelText('чертёж')).toBe(drawing);
    // Панель справа закрыта: тянуть можно только список.
    expect(screen.getAllByRole('separator')).toHaveLength(1);
  });
});

describe('панели узкого экрана: фокус и поворот', () => {
  it('текст в панели свойств переживает поворот, даже если на десктопе она была свёрнута', () => {
    const resize = stubWidth(true);
    useWorkspaceStore.setState({ rightCollapsed: true });
    render(shell());
    act(() => state().setCompactPane('right'));
    const text = screen.getByText('свойства');
    resize(false);
    expect(screen.getByText('свойства')).toBe(text);
  });

  it('список листов получает фокус, Esc закрывает его и возвращает фокус кнопке', () => {
    stubWidth(true);
    render(
      shell(
        <button type="button" data-pane="left">
          Листы
        </button>,
      ),
    );
    act(() => state().setCompactPane('left'));
    const list = screen.getByLabelText('Список листов');
    expect(list).toHaveFocus();
    const below = vi.fn();
    document.addEventListener('keydown', below);
    fireEvent.keyDown(list, { key: 'Escape' });
    document.removeEventListener('keydown', below);
    // Черновик и выбор под списком этого нажатия не видят.
    expect(below).not.toHaveBeenCalled();
    expect(state().compactPane).toBeNull();
    expect(screen.getByRole('button', { name: 'Листы' })).toHaveFocus();
  });
});

describe('useCaptureOnPlan', () => {
  const Probe = ({ capturing, drafted = false }: { capturing: boolean; drafted?: boolean }) => {
    useCaptureOnPlan(capturing, drafted);
    return null;
  };

  it('на время отметки участка панель закрывается и возвращается с формой', () => {
    stubWidth(true);
    act(() => state().openRight());
    const { rerender } = render(<Probe capturing={false} />);
    rerender(<Probe capturing />);
    expect(state().compactPane).toBeNull();
    rerender(<Probe capturing={false} drafted />);
    expect(state().compactPane).toBe('right');
  });

  it('отменённая отметка панель не открывает', () => {
    stubWidth(true);
    const { rerender } = render(<Probe capturing />);
    rerender(<Probe capturing={false} />);
    expect(state().compactPane).toBeNull();
  });

  it('отметка, начатая до поворота, на узком экране тоже открывает форму', () => {
    const resize = stubWidth(false);
    const { rerender } = render(<Probe capturing />);
    resize(true);
    expect(state().compactPane).toBeNull();
    rerender(<Probe capturing={false} drafted />);
    expect(state().compactPane).toBe('right');
  });

  it('на десктопе панель остаётся на месте', () => {
    stubWidth(false);
    useWorkspaceStore.setState({ rightCollapsed: false });
    const { rerender } = render(<Probe capturing={false} />);
    rerender(<Probe capturing />);
    rerender(<Probe capturing={false} />);
    expect(state().rightCollapsed).toBe(false);
    expect(state().compactPane).toBeNull();
  });
});
