import type { CadModelIfcRead } from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { BuildingIfcExport } from './BuildingIfcExport';

const api = vi.hoisted(() => ({
  readCadModelIfc: vi.fn(),
  createCadModelIfc: vi.fn(),
  downloadCadModelIfc: vi.fn(),
}));

vi.mock('@quantor/api-client', async (original) => ({
  ...(await original<object>()),
  ...api,
}));

const READY: CadModelIfcRead = {
  job_id: 'job-1',
  status: 'succeeded',
  created_at: '2026-12-25T12:00:00Z',
  error_message: null,
  file: {
    job_id: 'job-1',
    created_at: '2026-12-25T12:00:00Z',
    report: {
      floors_total: 3,
      floors_exported: 1,
      elements: { floor_slab: 1, monolith_wall: 4 },
      skipped: [
        { building: 'Корпус 1', floor: 'План 2 этажа', reason: 'вид не одобрен', count: 1 },
      ],
      unmapped_kinds: [],
      notes: [],
      size: 10,
      sha256: 'x',
    },
  },
};

const show = (data: CadModelIfcRead | null): void => {
  api.readCadModelIfc.mockResolvedValue({ data });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <BuildingIfcExport projectId="p1" />
    </QueryClientProvider>,
  );
};

describe('BuildingIfcExport', () => {
  beforeEach(() => vi.clearAllMocks());

  it('ставит выгрузку и показывает подготовку', async () => {
    api.createCadModelIfc.mockResolvedValue({ data: { ...READY, status: 'queued', file: null } });
    show(null);
    const button = await screen.findByRole('button', { name: 'Подготовить IFC' });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    expect(await screen.findByRole('button', { name: 'Готовим файл…' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Скачать IFC' })).toBeNull();
  });

  it('у готового файла показывает полноту и причины пропуска', async () => {
    show(READY);
    expect(await screen.findByRole('button', { name: 'Скачать IFC' })).toBeEnabled();
    expect(screen.getByText('Этажей в файле: 1 из 3, элементов: 5')).toBeInTheDocument();
    expect(screen.getByText('Корпус 1, План 2 этажа: вид не одобрен')).toBeInTheDocument();
  });

  it('показывает причину отказа и оставляет прежний файл', async () => {
    show({ ...READY, status: 'failed', error_message: 'Выгружать нечего' });
    expect(await screen.findByRole('alert')).toHaveTextContent('Выгружать нечего');
    expect(screen.getByRole('button', { name: 'Скачать IFC' })).toBeEnabled();
  });
});
