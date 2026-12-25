import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { CompactBar } from '@/components/workspace/CompactChrome';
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

const shell = () => (
  <WorkspaceShell
    tabs="шапка"
    toolbar="кнопки"
    leftTitle="Документ"
    left={<p>список листов</p>}
    center={<input aria-label="чертёж" />}
    rightTitle="CAD"
    right={<p>свойства</p>}
    status="статус"
  />
);

const state = () => useWorkspaceStore.getState();

afterEach(() => {
  vi.unstubAllGlobals();
  useWorkspaceStore.setState({ compactPane: null, leftCollapsed: false, rightCollapsed: false });
});

describe('рабочая область на узком экране', () => {
  it('панели закрыты, открывается одна из них, строки состояния и разделителей нет', () => {
    stubWidth(true);
    render(shell());
    const left = screen.getByLabelText('Панель документов и распознавания');
    const right = screen.getByLabelText('Панель свойств');
    expect(left).toHaveClass('hidden');
    expect(right).toHaveClass('hidden');
    expect(screen.queryByText('статус')).not.toBeInTheDocument();
    expect(screen.queryAllByRole('separator')).toHaveLength(0);

    act(() => state().openRight());
    expect(right).not.toHaveClass('hidden');
    expect(left).toHaveClass('hidden');
    act(() => screen.getByRole('button', { name: 'Закрыть: Панель свойств' }).click());
    expect(right).toHaveClass('hidden');
  });

  it('свёрнутая на десктопе панель на узком экране открывается целиком', () => {
    stubWidth(true);
    useWorkspaceStore.setState({ rightCollapsed: true, compactPane: 'right' });
    render(shell());
    expect(screen.getByLabelText('Панель свойств')).not.toHaveClass('hidden');
  });

  it('поворот экрана не пересоздаёт чертёж', () => {
    const resize = stubWidth(true);
    render(shell());
    const drawing = screen.getByLabelText('чертёж');
    resize(false);
    expect(screen.getByLabelText('чертёж')).toBe(drawing);
    expect(screen.getByText('статус')).toBeInTheDocument();
    expect(screen.getAllByRole('separator')).toHaveLength(2);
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
      <WorkspaceShell
        tabs="шапка"
        toolbar={
          <button type="button" data-pane="left">
            Листы
          </button>
        }
        leftTitle="Документ"
        left={<p>список листов</p>}
        center="чертёж"
        rightTitle="CAD"
        right="свойства"
        status="статус"
      />,
    );
    act(() => state().setCompactPane('left'));
    const list = screen.getByLabelText('Панель документов и распознавания');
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

describe('CompactBar', () => {
  const props = {
    total: 3,
    rightLabel: 'Проверка',
    onPrevious: vi.fn(),
    onNext: vi.fn(),
    onFit: vi.fn(),
    onOpen3d: null,
  };

  it('кнопка панели открывает её и закрывает повторно, крайние листы не листаются', () => {
    const onPane = vi.fn();
    const { rerender } = render(<CompactBar {...props} position={1} pane={null} onPane={onPane} />);
    screen.getByRole('button', { name: 'Проверка' }).click();
    expect(onPane).toHaveBeenLastCalledWith('right');
    expect(screen.getByRole('button', { name: 'Предыдущий лист' })).toBeDisabled();

    rerender(<CompactBar {...props} position={3} pane="right" onPane={onPane} />);
    screen.getByRole('button', { name: 'Проверка' }).click();
    expect(onPane).toHaveBeenLastCalledWith(null);
    expect(screen.getByRole('button', { name: 'Следующий лист' })).toBeDisabled();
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
    const { rerender } = render(<Probe capturing={false} />);
    rerender(<Probe capturing />);
    rerender(<Probe capturing={false} />);
    expect(state().rightCollapsed).toBe(false);
    expect(state().compactPane).toBeNull();
  });
});
