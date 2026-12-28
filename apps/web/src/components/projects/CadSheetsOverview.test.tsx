import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { CadSheetsOverview, type ICadSheetsOverviewProps } from './CadSheetsOverview';

const overview = (overrides: Partial<ICadSheetsOverviewProps> = {}) => {
  const props: ICadSheetsOverviewProps = {
    plansCount: 5,
    withoutCadCount: 3,
    launchableCount: 3,
    staleCount: 0,
    running: false,
    totalSheetsCount: 7,
    doneCount: 1,
    failedCount: 0,
    runningCount: 0,
    filter: 'all',
    onFilterChange: vi.fn(),
    ...overrides,
  };
  render(<CadSheetsOverview {...props} />);
  return props;
};

describe('сводка листов CAD', () => {
  it('считает планы и показывает старые расчёты', () => {
    overview({ staleCount: 4 });
    expect(
      screen.getByText('Планов: 5 · запускались: 2 · без контуров: 3 · доступен пересчёт: 4'),
    ).toBeInTheDocument();
    expect(screen.getByText('2 / 5 запускались')).toBeInTheDocument();
  });

  it('когда все планы запускались: единая сводка без «без контуров»', () => {
    overview({ withoutCadCount: 0 });
    expect(screen.getByText('Планов: 5 · запускались все')).toBeInTheDocument();
    expect(screen.getByText('5 / 5 запускались')).toBeInTheDocument();
  });

  it('фильтр: счётчики и выбор', async () => {
    const props = overview();
    const filters = within(screen.getByRole('group', { name: 'Фильтр листов по состоянию' }));
    expect(filters.getByRole('button', { name: /Все/ })).toHaveTextContent('7');
    await userEvent.click(filters.getByRole('button', { name: /Приняты/ }));
    expect(props.onFilterChange).toHaveBeenCalledWith('done');
  });
});
