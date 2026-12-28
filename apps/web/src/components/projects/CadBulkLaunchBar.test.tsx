import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { CadBulkLaunchBar, type ICadBulkLaunchBarProps } from './CadBulkLaunchBar';

const bar = (overrides: Partial<ICadBulkLaunchBarProps> = {}) => {
  const props: ICadBulkLaunchBarProps = {
    launchableCount: 3,
    selectedCount: 0,
    running: false,
    total: 0,
    finished: 0,
    failures: [],
    staleCount: 0,
    staleRecomputableCount: 0,
    staleOnly: false,
    onStaleOnlyChange: vi.fn(),
    onRecomputeStale: vi.fn(),
    onToggleAll: vi.fn(),
    onLaunch: vi.fn(),
    onStop: vi.fn(),
    ...overrides,
  };
  return { props, ...render(<CadBulkLaunchBar {...props} />) };
};

describe('панель массового запуска', () => {
  it('кнопка с числом выбранных; пока ничего не выбрано - неактивна', () => {
    bar();
    expect(screen.getByRole('button', { name: 'Построить контуры (0)' })).toBeDisabled();
  });

  it('второй способ на странице: кнопка названа по источнику', () => {
    bar({ secondary: true, selectedCount: 2 });
    expect(screen.getByRole('button', { name: 'Построить по планам АР (2)' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: /Построить контуры/ })).toBeNull();
  });

  it('частичный выбор: чекбокс неопределённый, «выбрать все» выбирает все доступные', async () => {
    const user = userEvent.setup();
    const { props } = bar({ selectedCount: 1 });
    const all = screen.getByRole<HTMLInputElement>('checkbox', { name: 'Выбрать все доступные' });
    expect(all.indeterminate).toBe(true);
    expect(all.checked).toBe(false);

    await user.click(all);
    expect(props.onToggleAll).toHaveBeenCalledWith(true);
  });

  it('выбраны все доступные: чекбокс отмечен, повторный щелчок снимает выбор', async () => {
    const user = userEvent.setup();
    const { props } = bar({ selectedCount: 3 });
    const all = screen.getByRole<HTMLInputElement>('checkbox', { name: 'Выбрать все доступные' });
    expect(all.checked).toBe(true);
    expect(all.indeterminate).toBe(false);

    await user.click(all);
    expect(props.onToggleAll).toHaveBeenCalledWith(false);
  });

  it('доступных листов нет: «выбрать все» неактивен', () => {
    bar({ launchableCount: 0 });
    expect(screen.getByRole('checkbox', { name: 'Выбрать все доступные' })).toBeDisabled();
  });

  it('запуск: кнопка вызывает обработчик', async () => {
    const user = userEvent.setup();
    const { props } = bar({ selectedCount: 2 });
    await user.click(screen.getByRole('button', { name: 'Построить контуры (2)' }));
    expect(props.onLaunch).toHaveBeenCalledTimes(1);
  });

  it('идёт партия: прогресс, «Остановить», выбор заблокирован', async () => {
    const user = userEvent.setup();
    const { props } = bar({ selectedCount: 3, running: true, total: 3, finished: 1 });
    expect(screen.getByText('Листов: закончено 1 из 3, идёт 2')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Построить/ })).not.toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Выбрать все доступные' })).toBeDisabled();

    await user.click(screen.getByRole('button', { name: 'Остановить' }));
    expect(props.onStop).toHaveBeenCalledTimes(1);
  });

  it('устаревших листов нет: фильтра и пересчёта нет', () => {
    bar();
    expect(
      screen.queryByRole('checkbox', { name: 'Только старые расчёты' }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Пересчитать старые расчёты/ }),
    ).not.toBeInTheDocument();
  });

  it('устаревшие листы: фильтр и «Пересчитать старые расчёты»', async () => {
    const user = userEvent.setup();
    const { props } = bar({ staleCount: 4, staleRecomputableCount: 3 });
    await user.click(screen.getByRole('checkbox', { name: 'Только старые расчёты' }));
    expect(props.onStaleOnlyChange).toHaveBeenCalledWith(true);
    await user.click(screen.getByRole('button', { name: 'Пересчитать старые расчёты (3)' }));
    expect(props.onRecomputeStale).toHaveBeenCalledTimes(1);
  });

  it('идёт партия или пересчитывать нечего: пересчёт устаревших заблокирован', () => {
    bar({ staleCount: 2, staleRecomputableCount: 2, running: true, total: 2 });
    expect(screen.getByRole('button', { name: 'Пересчитать старые расчёты (2)' })).toBeDisabled();
  });

  it('партия закончена: итог и ошибки по листам', () => {
    bar({
      total: 3,
      finished: 3,
      failures: [{ pageIndex: 1, label: 'Лист 2', message: 'Сервер недоступен' }],
    });
    expect(screen.getByText('Листов: закончено 3 из 3')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('Листов с ошибкой: 1');
    expect(screen.getByText('Лист 2: Сервер недоступен')).toBeInTheDocument();
  });
});
