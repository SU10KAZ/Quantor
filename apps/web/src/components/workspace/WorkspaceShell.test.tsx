import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { WorkspaceShell } from './WorkspaceShell';
import { PANE_LIMITS, useWorkspaceStore } from '@/store/workspace';

/**
 * Каркас рабочей области.
 *
 * Чертёж - главное: справа ничего, пока не попросят; панели меняют ширину, центр остаётся слотом,
 * а разделитель управляется с клавиатуры.
 */

const initial = useWorkspaceStore.getState();

const onCloseRight = vi.fn();

const renderShell = (footer: ReactNode = null) =>
  render(
    <WorkspaceShell
      header={<span>шапка</span>}
      leftTitle="Листы, 12"
      left={<span>левая панель</span>}
      center={<span>чертёж</span>}
      rightTitle="Исправить лист"
      right={<span>панель листа</span>}
      onCloseRight={onCloseRight}
      footer={footer}
    />,
  );

describe('каркас рабочей области', () => {
  beforeEach(() => {
    useWorkspaceStore.setState(initial, true);
    onCloseRight.mockClear();
  });

  it('открывается с чертежом и списком: панель закрыта, но остаётся в дереве', () => {
    renderShell();

    for (const text of ['шапка', 'Листы, 12', 'левая панель', 'чертёж']) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
    // Черновик замечания и несохранённые параметры живут внутри панели и не должны пропадать.
    expect(screen.getByLabelText('Панель листа')).toHaveClass('hidden');
    expect(screen.getByText('панель листа')).toBeInTheDocument();
  });

  it('открытую панель закрывает крестик: решает страница, а не каркас', async () => {
    const user = userEvent.setup();
    useWorkspaceStore.setState({ rightCollapsed: false });
    renderShell();

    expect(screen.getByLabelText('Панель листа')).not.toHaveClass('hidden');
    await user.click(screen.getByRole('button', { name: 'Закрыть: Панель листа' }));
    expect(onCloseRight).toHaveBeenCalledTimes(1);
    expect(useWorkspaceStore.getState().rightCollapsed).toBe(false);
  });

  it('нижний ряд есть, только когда его передали', () => {
    const { unmount } = renderShell();
    expect(screen.queryByText('низ')).not.toBeInTheDocument();
    unmount();
    renderShell(<span>низ</span>);
    expect(screen.getByText('низ')).toBeInTheDocument();
  });

  it('центр принимает произвольное содержимое', () => {
    // Просмотрщик встанет сюда в промте 07, и раскладку менять не придётся.
    renderShell();

    expect(screen.getByRole('main')).toHaveTextContent('чертёж');
  });

  describe('сворачивание панелей', () => {
    it('свёрнутая левая панель прячет содержимое и предлагает развернуть', async () => {
      const user = userEvent.setup();
      useWorkspaceStore.setState({ leftCollapsed: true });
      renderShell();

      expect(screen.getByLabelText('Список листов (свёрнут)')).toBeInTheDocument();
      expect(screen.queryByText('левая панель')).not.toBeInTheDocument();

      const expand = screen.getByTitle(/Развернуть/);

      expect(expand).toHaveAttribute('aria-expanded', 'false');

      await user.click(expand);
      expect(useWorkspaceStore.getState().leftCollapsed).toBe(false);
    });

    it('у свёрнутой панели нет разделителя — тянуть нечего', () => {
      useWorkspaceStore.setState({ leftCollapsed: true, rightCollapsed: false });
      renderShell();

      expect(screen.queryByLabelText('Ширина списка листов')).not.toBeInTheDocument();
      expect(screen.getByLabelText('Ширина панели')).toBeInTheDocument();
    });
  });

  describe('разделитель', () => {
    it('объявляет пределы для программ чтения с экрана', () => {
      renderShell();

      const splitter = screen.getByLabelText('Ширина списка листов');

      expect(splitter).toHaveAttribute('role', 'separator');
      expect(splitter).toHaveAttribute('aria-valuemin', String(PANE_LIMITS.MIN_LEFT));
      expect(splitter).toHaveAttribute('aria-valuemax', String(PANE_LIMITS.MAX_LEFT));
    });

    it('стрелки меняют ширину панели', async () => {
      const user = userEvent.setup();
      renderShell();

      const splitter = screen.getByLabelText('Ширина списка листов');
      splitter.focus();
      await user.keyboard('{ArrowRight}');

      const width = useWorkspaceStore.getState().leftWidth;
      expect(width).not.toBeNull();
      expect(width).toBeGreaterThan(PANE_LIMITS.MIN_LEFT);
    });

    it('ширина не выходит за пределы', () => {
      const { setLeftWidth, setRightWidth } = useWorkspaceStore.getState();

      setLeftWidth(10_000);
      setRightWidth(0);

      expect(useWorkspaceStore.getState().leftWidth).toBe(PANE_LIMITS.MAX_LEFT);
      expect(useWorkspaceStore.getState().rightWidth).toBe(PANE_LIMITS.MIN_RIGHT);
    });
  });

  describe('состояние области', () => {
    it('видимость типов областей переключается', () => {
      const { toggleType } = useWorkspaceStore.getState();

      toggleType('stamp');
      expect(useWorkspaceStore.getState().hiddenTypes.has('stamp')).toBe(true);

      toggleType('stamp');
      expect(useWorkspaceStore.getState().hiddenTypes.has('stamp')).toBe(false);
    });

    it('слой распознавания скрыт по умолчанию', () => {
      expect(useWorkspaceStore.getState().overlayVisible).toBe(false);
    });
  });
});
