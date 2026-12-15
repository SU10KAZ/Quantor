import type * as ApiClient from '@quantor/api-client';
import type {
  CadProjectSummaryRead,
  CadQueueItemRead,
  CadQueueRead,
  CadScaleNeededRead,
} from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  queue: vi.fn(),
  summary: vi.fn(),
  scaleNeeded: vi.fn(),
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof ApiClient>()),
  readCadQueue: mocks.queue,
  readCadSummary: mocks.summary,
  readCadScaleNeeded: mocks.scaleNeeded,
}));

import { CadQueuePopover } from './CadQueuePopover';

const item = (overrides: Partial<CadQueueItemRead> = {}): CadQueueItemRead => ({
  job_id: 'j-1',
  job_type: 'cad_pdf_convert',
  status: 'queued',
  revision_id: 'rev-1',
  document_id: 'doc-1',
  document_name: 'АР План.pdf',
  pages: [0],
  created_at: '2026-11-12T10:00:00Z',
  started_at: null,
  finished_at: null,
  attempt: 1,
  max_attempts: 3,
  ahead: null,
  error_code: null,
  ...overrides,
});

const summaryData: CadProjectSummaryRead = {
  sheets_total: 4,
  sheets_done: 2,
  sheets_running: 0,
  sheets_failed: 0,
  sheets_idle: 2,
  documents_total: 1,
};

const renderPopover = () =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <div>
        <button type="button">Внешняя кнопка</button>
        <CadQueuePopover projectId="p-1" />
      </div>
    </QueryClientProvider>,
  );

describe('CadQueuePopover', () => {
  beforeEach(() => {
    mocks.queue.mockReset();
    mocks.summary.mockReset();
    mocks.scaleNeeded.mockReset();
    mocks.summary.mockResolvedValue({ data: summaryData });
    mocks.scaleNeeded.mockResolvedValue({
      data: { total: 0, items: [] } satisfies CadScaleNeededRead,
    });
  });

  it('в покое показывает idle-состояние и открывает поповер очереди по клику', async () => {
    const user = userEvent.setup();
    mocks.queue.mockResolvedValue({
      data: { items: [], running_total: 0, queued_total: 0 } satisfies CadQueueRead,
    });
    renderPopover();

    const trigger = screen.getByTestId('cad-queue-trigger');
    await waitFor(() => expect(mocks.queue).toHaveBeenCalled());
    expect(trigger).toHaveAttribute('data-state', 'idle');
    expect(trigger).toHaveAttribute('aria-expanded', 'false');

    await user.click(trigger);
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    const dialog = screen.getByRole('dialog', { name: 'Очередь CAD' });
    expect(dialog).toBeInTheDocument();
    expect(await screen.findByText('Заданий CAD нет')).toBeInTheDocument();

    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog', { name: 'Очередь CAD' })).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('при выполняющемся задании переходит в running и показывает счётчик', async () => {
    mocks.queue.mockResolvedValue({
      data: {
        items: [item({ status: 'running' }), item({ job_id: 'j-2', status: 'queued' })],
        running_total: 1,
        queued_total: 1,
      } satisfies CadQueueRead,
    });
    renderPopover();

    const trigger = screen.getByTestId('cad-queue-trigger');
    await waitFor(() => expect(trigger).toHaveAttribute('data-state', 'running'));
    expect(trigger).toHaveTextContent('2');
    expect(trigger).toHaveAttribute('aria-label', 'Очередь CAD: выполняется 1, в очереди 1');
  });

  it('при ожидании в очереди переходит в queued и закрывается кликом снаружи', async () => {
    const user = userEvent.setup();
    mocks.queue.mockResolvedValue({
      data: {
        items: [item({ status: 'queued' })],
        running_total: 0,
        queued_total: 1,
      } satisfies CadQueueRead,
    });
    mocks.scaleNeeded.mockResolvedValue({
      data: {
        total: 1,
        items: [
          {
            document_id: 'doc-1',
            document_title: 'АР План.pdf',
            revision_id: 'rev-1',
            page_index: 0,
            page_label: null,
            sheet_position: 1,
            reason: 'scale_missing',
            convert_job_id: 'job-1',
            view: null,
          },
        ],
      } satisfies CadScaleNeededRead,
    });
    renderPopover();

    const trigger = screen.getByTestId('cad-queue-trigger');
    await waitFor(() => expect(trigger).toHaveAttribute('data-state', 'queued'));
    expect(trigger).toHaveTextContent('1');
    expect(trigger).toHaveAttribute('aria-label', 'Очередь CAD: в очереди 1, нужен масштаб: 1');

    await user.click(trigger);
    expect(await screen.findByText('Нужен масштаб: 1')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Внешняя кнопка' }));
    expect(screen.queryByRole('dialog', { name: 'Очередь CAD' })).not.toBeInTheDocument();
  });
});
