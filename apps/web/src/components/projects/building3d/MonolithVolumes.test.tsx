import type * as Api from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';

import { MonolithVolumes } from './MonolithVolumes';

const api = vi.hoisted(() => ({
  listCadMonolithVolumes: vi.fn(),
  createCadMonolithJob: vi.fn(),
  readCadSlabEstimate: vi.fn(),
  exportCadSlabEstimates: vi.fn(),
}));
vi.mock('@quantor/api-client', async (original) => ({ ...(await original<typeof Api>()), ...api }));
vi.mock('@/lib/session', () => ({ useHasPermission: () => true }));

afterEach(() => vi.resetAllMocks());

function volume(
  id: string,
  changes: Partial<Api.CadMonolithVolumeRead> = {},
): Api.CadMonolithVolumeRead {
  return {
    revision_id: id,
    filename: `${id}.pdf`,
    source_sha256: id,
    status: null,
    suggested: true,
    can_start: true,
    published_job_id: null,
    sheet_count: 0,
    ...changes,
  };
}

it('запускает только новые выбранные PDF без дублей и продолжает после отказа одного тома', async () => {
  const user = userEvent.setup();
  api.listCadMonolithVolumes.mockResolvedValue({
    data: [
      volume('КР1'),
      volume('повтор', { source_sha256: 'КР1' }),
      volume('КР2'),
      volume('АР', { suggested: false }),
      volume('занят', { can_start: false, status: 'running' }),
    ],
  });
  api.createCadMonolithJob.mockRejectedValueOnce(new Error('conflict')).mockResolvedValue({});
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MonolithVolumes projectId="p" onOpen={vi.fn()} />
    </QueryClientProvider>,
  );
  await user.click(await screen.findByText('Разобрать новые тома · 2'));
  expect(await screen.findByRole('alert')).toHaveTextContent('КР1.pdf');
  expect(api.createCadMonolithJob.mock.calls.map(([r]) => r.path.revision_id)).toEqual([
    'КР1',
    'КР2',
  ]);
  await user.click(screen.getByText(/Все PDF/));
  expect(screen.getByLabelText('АР.pdf')).not.toBeChecked();
});

it('открывает контрольный разрез и исходный план на разных страницах того же тома', async () => {
  const user = userEvent.setup();
  const onOpen = vi.fn();
  api.listCadMonolithVolumes.mockResolvedValue({
    data: [volume('КР', { can_start: false, published_job_id: 'j' })],
  });
  api.readCadSlabEstimate.mockResolvedValue({
    data: {
      revision_id: 'КР',
      job_id: 'j',
      source_sha256: 'КР',
      rows: [
        {
          view: '6.1',
          page: 6,
          grid: '3',
          floor: 4,
          level_source: 'section',
          section_page: 19,
          top_mm: 8200,
          thickness_mm: 200,
          area_m2: 100,
          volume_m3: 20,
          holes: 0,
        },
      ],
      excluded: {},
      subtotal_m3: 20,
      mode: 'floor_assembly',
    },
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MonolithVolumes projectId="p" onOpen={onOpen} />
    </QueryClientProvider>,
  );
  await user.click(await screen.findByText('Разрез · стр. 19'));
  await user.click(screen.getByText('6.1'));
  expect(onOpen.mock.calls).toEqual([
    ['КР', 19],
    ['КР', 6],
  ]);
});

it('показывает объём до вычета отдельно и открывает верхний план интервала', async () => {
  const user = userEvent.setup();
  const onOpen = vi.fn();
  api.listCadMonolithVolumes.mockResolvedValue({
    data: [volume('КР', { can_start: false, published_job_id: 'j' })],
  });
  api.readCadSlabEstimate.mockResolvedValue({
    data: {
      revision_id: 'КР',
      job_id: 'j',
      source_sha256: 'КР',
      rows: [],
      excluded: {},
      subtotal_m3: 20,
      mode: 'floor_assembly',
      joints: {
        gross_only: true,
        gross_m3: 4.5,
        floors: [
          { grid: '1', floor: 3, view: '5.1', upper_view: '7.1', gap_mm: 3000, gross_m3: 4.5 },
          { grid: '1', floor: 4, view: '7.1', upper_view: null, gap_mm: null, gross_m3: null },
        ],
      },
    },
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MonolithVolumes projectId="p" onOpen={onOpen} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(/Стены и колонны до вычета капителей: 4,50/)).toBeInTheDocument();
  expect(screen.queryByText(/Вычтены пересечения/)).toBeNull();
  await user.click(screen.getByText(/По нижнему сечению · интервалов: 1/));
  await user.click(screen.getAllByText('7.1')[0]!);
  expect(onOpen).toHaveBeenCalledWith('КР', 7);
});

it('открывает причины по исходному листу, в Excel передаёт только выбранную публикацию', async () => {
  const user = userEvent.setup();
  const onOpen = vi.fn();
  api.listCadMonolithVolumes.mockResolvedValue({
    data: [
      volume('КР1', { can_start: false, published_job_id: 'j1' }),
      volume('КР2', { can_start: false, published_job_id: 'j2' }),
    ],
  });
  api.readCadSlabEstimate.mockImplementation(({ path, query }) =>
    Promise.resolve({
      data: {
        revision_id: path.revision_id,
        job_id: query.job_id,
        source_sha256: path.revision_id,
        rows: [],
        excluded: { '7.1': 'Нет отметки' },
        subtotal_m3: null,
        mode: 'single_plan',
      },
    }),
  );
  api.exportCadSlabEstimates.mockRejectedValue(new Error('stale'));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MonolithVolumes projectId="p" onOpen={onOpen} />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(screen.getAllByText(/Объём не определён/)).toHaveLength(2));
  await user.click(screen.getAllByText(/Вне расчёта/)[1]!);
  await user.click(screen.getAllByText('7.1')[1]!);
  expect(onOpen).toHaveBeenCalledWith('КР2', 7);
  await user.click(screen.getByLabelText('КР1.pdf'));
  await user.click(screen.getByText('Excel для проверки · 1'));
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось собрать Excel');
  expect(api.exportCadSlabEstimates).toHaveBeenCalledWith(
    expect.objectContaining({ body: { publications: { КР2: 'j2' } } }),
  );
});

it('рядом с объёмом по листам пустой прежний расчёт не показан, а непустой назван другим', async () => {
  api.listCadMonolithVolumes.mockResolvedValue({
    data: [volume('КР', { can_start: false, published_job_id: 'j' })],
  });
  const estimate = {
    revision_id: 'КР',
    job_id: 'j',
    source_sha256: 'КР',
    rows: [],
    excluded: { '7': 'Нет плиты' },
    subtotal_m3: null as number | null,
    mode: 'single_plan',
    sheet_volumes: {
      generator_version: 'cad_monolith.test',
      masks_sha256: 'abcdef0123456789',
      accepted: false,
      hold: null,
      sheets: [],
      rows: [],
      not_counted: [],
      unmasked_pages: [],
      other_pages: [],
      volumes_m3: { slab: 280 },
      total_m3: 280 as number | null,
    },
  };
  const show = (data: object) => {
    api.readCadSlabEstimate.mockResolvedValue({ data });
    return render(
      <QueryClientProvider client={new QueryClient()}>
        <MonolithVolumes projectId="p" onOpen={vi.fn()} />
      </QueryClientProvider>,
    );
  };
  let view = show(estimate);
  expect(await screen.findByText(/Монолит по листам: 280,0/)).toBeInTheDocument();
  expect(screen.queryByText(/Объём не определён/)).toBeNull();
  expect(screen.queryByText(/Вне расчёта/)).toBeNull();
  view.unmount();

  view = show({ ...estimate, subtotal_m3: 20 });
  expect(await screen.findByText(/Базовые плиты: 20,00 м³/)).toHaveTextContent(
    'Другой расчёт, с объёмом по листам не складывать. Базовые плиты: 20,00 м³ · По отдельным планам',
  );
  view.unmount();

  // Объёма по листам нет — причины прежнего расчёта остаются.
  show({ ...estimate, sheet_volumes: { ...estimate.sheet_volumes, total_m3: null } });
  expect(await screen.findByText(/^Объём не определён/)).toBeInTheDocument();
  expect(screen.getByText(/Вне расчёта: 1/)).toBeInTheDocument();
});
