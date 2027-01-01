import type { CadModelIfcRead, CadModelIfcVerificationRead } from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { MODEL_IFC_POLL_MS } from '@/lib/cad/model-ifc-queries';

import { BuildingIfcExport } from './BuildingIfcExport';

const api = vi.hoisted(() => ({
  readCadModelIfc: vi.fn(),
  createCadModelIfc: vi.fn(),
  downloadCadModelIfc: vi.fn(),
  downloadCadModelIfcReport: vi.fn(),
}));

vi.mock('@quantor/api-client', async (original) => ({
  ...(await original<object>()),
  ...api,
}));

const READY = {
  job_id: 'job-1',
  status: 'succeeded',
  created_at: '2026-12-25T12:00:00Z',
  error_message: null,
  file: {
    job_id: 'job-1',
    created_at: '2026-12-25T12:00:00Z',
    verification: null,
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
} satisfies CadModelIfcRead;

const withVerification = (
  verification: Omit<CadModelIfcVerificationRead, 'job_id' | 'created_at'>,
  viewDefinition = 'ReferenceView_V1.2',
): CadModelIfcRead => ({
  ...READY,
  file: {
    ...READY.file,
    report: { ...READY.file.report, view_definition: viewDefinition },
    verification: { job_id: 'verify-1', created_at: READY.created_at, ...verification },
  },
});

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
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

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

  it('показывает сводку до раскрытия и сохраняет все строки с корпусом и этажом', async () => {
    const view = { building: 'Корпус 1', floor: 'План 2 этажа' };
    const skipped = [
      { ...view, reason: 'Вид не одобрен' },
      { ...view, reason: 'Проём не вырезан', count: 4 },
      { ...view, reason: 'Нет высоты стены и толщины плиты', count: 2 },
      { ...view, reason: 'Проем не подтверждён' },
    ];
    show({ ...READY, file: { ...READY.file, report: { ...READY.file.report, skipped } } });

    const summary = await screen.findByRole('list', { name: 'Сводка не вошедших' });
    expect(summary).toBeVisible();
    const rows = within(summary).getAllByRole('listitem');
    expect(rows.map((row) => row.textContent)).toEqual([
      'Проёмы: 5',
      'Высоты стен/колонн: 2',
      'Прочее: 1',
    ]);

    fireEvent.click(screen.getByText(`Не вошло: ${skipped.length}`));
    const details = within(screen.getByRole('list', { name: 'Не вошло в IFC' }));
    expect(details.getAllByRole('listitem')).toHaveLength(skipped.length);
    expect(details.getByText('Корпус 1, План 2 этажа: Проём не вырезан (4)')).toBeVisible();
  });

  it('без пропусков не показывает сводку и раскрываемый список', async () => {
    show({ ...READY, file: { ...READY.file, report: { ...READY.file.report, skipped: [] } } });
    expect(await screen.findByRole('button', { name: 'Скачать IFC' })).toBeEnabled();
    expect(screen.queryByRole('list', { name: 'Сводка не вошедших' })).toBeNull();
    expect(screen.queryByText(/Не вошло:/)).toBeNull();
  });

  it('показывает причину отказа и оставляет прежний файл', async () => {
    show({ ...READY, status: 'failed', error_message: 'Выгружать нечего' });
    expect(await screen.findByRole('alert')).toHaveTextContent('Выгружать нечего');
    expect(screen.getByRole('button', { name: 'Скачать IFC' })).toBeEnabled();
  });

  it('показывает профиль Москвы и скачивает HTML-отчёт по заданию выгрузки', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(() => undefined);
    const revoke = vi.fn();
    vi.stubGlobal(
      'URL',
      class extends URL {
        static override createObjectURL = () => 'blob:report';
        static override revokeObjectURL = revoke;
      },
    );
    api.downloadCadModelIfcReport.mockResolvedValue({ data: new Blob(['<html></html>']) });
    show(
      withVerification({
        status: 'succeeded',
        moscow_content_verified: true,
        report_ready: true,
        submission_ready: false,
      }),
    );
    expect(await screen.findByText('Профиль IFC: ReferenceView_V1.2 (Москва)')).toBeInTheDocument();
    expect(
      screen.getByText('Проверка RV 1.2 пройдена (требуются внешние проверки для сдачи)'),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Скачать отчёт проверки' }));
    await waitFor(() => expect(click).toHaveBeenCalledOnce());
    expect(api.downloadCadModelIfcReport).toHaveBeenCalledWith({
      throwOnError: true,
      parseAs: 'blob',
      path: { project_id: 'p1', job_id: 'job-1' },
    });
    expect(click.mock.contexts[0]).toHaveProperty('download', 'quantor-ifc-report-p1.html');
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(revoke).toHaveBeenCalledWith('blob:report');
  });

  it('для CoordinationView показывает несовпадение профиля и доступный отчёт', async () => {
    show(
      withVerification(
        {
          status: 'succeeded',
          moscow_reference_view_ok: false,
          moscow_content_verified: false,
          report_ready: true,
        },
        'CoordinationView',
      ),
    );
    expect(await screen.findByText('Профиль IFC: CoordinationView')).toBeInTheDocument();
    expect(
      screen.getByText('Проверка завершена: профиль не ReferenceView_V1.2'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Скачать отчёт проверки' })).toBeEnabled();
  });

  it('при несовпадении профиля добавляет число замечаний', async () => {
    show(
      withVerification({
        status: 'succeeded',
        moscow_reference_view_ok: false,
        issues: ['Замечание'],
        schema_issues: ['Ошибка схемы'],
      }),
    );
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Проверка завершена: профиль не ReferenceView_V1.2 · замечаний: 2',
    );
  });

  it('опрашивает проверку в очереди и в работе до появления результата', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.readCadModelIfc
      .mockResolvedValueOnce({ data: withVerification({ status: 'queued' }) })
      .mockResolvedValueOnce({ data: withVerification({ status: 'running' }) });
    show(
      withVerification({
        status: 'succeeded',
        issues: ['Замечание'],
        disallowed_entities: ['IfcProxy'],
        schema_issues: ['Ошибка схемы'],
        report_ready: true,
      }),
    );
    expect(await screen.findByText('Проверка IFC выполняется…')).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(MODEL_IFC_POLL_MS));
    expect(api.readCadModelIfc).toHaveBeenCalledTimes(2);
    expect(screen.getByText('Проверка IFC выполняется…')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Скачать отчёт проверки' })).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(MODEL_IFC_POLL_MS));
    expect(await screen.findByText('Проверка выявила замечания (3)')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Скачать отчёт проверки' })).toBeEnabled();
    await act(() => vi.advanceTimersByTimeAsync(MODEL_IFC_POLL_MS * 2));
    expect(api.readCadModelIfc).toHaveBeenCalledTimes(3);
  });

  it('при сбое проверки предупреждает и оставляет скачивание IFC доступным', async () => {
    show(withVerification({ status: 'failed', error_message: 'Истекло время ожидания' }));
    expect(
      await screen.findByText('Проверка IFC не выполнена: Истекло время ожидания'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Скачать IFC' })).toBeEnabled();
  });

  it('без проверки не показывает её статус и кнопку отчёта', async () => {
    show(READY);
    expect(await screen.findByRole('button', { name: 'Скачать IFC' })).toBeEnabled();
    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Скачать отчёт проверки' })).toBeNull();
  });
});
