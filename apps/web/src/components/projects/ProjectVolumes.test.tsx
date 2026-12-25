import * as client from '@quantor/api-client';
import type { ProjectVolumeGroupRead, ProjectVolumesRead } from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ProjectVolumes } from './ProjectVolumes';

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readProjectVolumes: vi.fn(),
  computeProjectVolumes: vi.fn(),
  listRevisionSheets: vi.fn(),
}));

const ok = (data: unknown) => Promise.resolve({ data }) as never;

const sheet = (page: number) => ({
  label: `План · лист ${page + 1}`,
  revision_id: 'r1',
  job_id: 'j1',
  page_index: page,
  view: 1,
  note: null,
});

const masonry: ProjectVolumeGroupRead = {
  kind: 'masonry',
  title: 'Кладка',
  quantities: [{ unit: 'm3', value: 12.5 }],
  incomplete: true,
  incomplete_reason: 'у части конструкций нет высоты или толщины',
  unavailable: null,
  objects: [
    {
      group_key: 'masonry|200|',
      title: 'Кладка, 200 мм',
      quantities: [{ unit: 'm3', value: 12.5 }],
      incomplete: true,
      sources: [0, 1, 2, 3, 4, 5, 6].map(sheet),
    },
  ],
};

const door: ProjectVolumeGroupRead = {
  kind: 'door',
  title: 'Двери',
  quantities: [],
  incomplete: false,
  incomplete_reason: null,
  objects: [],
  unavailable: 'в результатах конструкций нет дверных проёмов',
};

const volumes = (patch: Partial<ProjectVolumesRead> = {}): ProjectVolumesRead => ({
  computed_at: '2026-12-25T09:20:00Z',
  stale: false,
  sheets_counted: 7,
  groups: [masonry, door],
  warnings: ['Типовых листов: 1.'],
  skipped_sheets: ['Лист 9: конструкций нет'],
  ...patch,
});

const empty = volumes({
  computed_at: null,
  sheets_counted: 0,
  groups: [],
  warnings: [],
  skipped_sheets: [],
});

const mount = () =>
  render(
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
        })
      }
    >
      <ProjectVolumes projectId="p1" />
    </QueryClientProvider>,
  );

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(client.listRevisionSheets).mockReturnValue(ok({ items: [] }));
});

describe('объёмы на главной проекта', () => {
  it('не считали: кнопка расчёта, после него - свод', async () => {
    vi.mocked(client.readProjectVolumes).mockReturnValue(ok(empty));
    vi.mocked(client.computeProjectVolumes).mockReturnValue(ok(volumes()));
    mount();
    await userEvent.click(await screen.findByRole('button', { name: 'Посчитать объёмы' }));
    expect(await screen.findByText(/Посчитано по 7 листам/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Посчитать объёмы' })).toBeNull();
  });

  it('неполный вид с причиной, отсутствующий - «не посчитано», листы - ссылками', async () => {
    vi.mocked(client.readProjectVolumes).mockReturnValue(ok(volumes()));
    mount();
    const row = await screen.findByRole('button', { name: /Кладка/ });
    expect(screen.getByRole('table')).toHaveTextContent('12,5 м³');
    expect(screen.getByText(/неполно: у части конструкций/)).toBeInTheDocument();
    expect(screen.getByText(/не посчитано: в результатах конструкций/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Сверить с ВОР' })).toHaveAttribute(
      'href',
      '/projects/p1/vor',
    );
    const skipped = screen.getByRole('button', { name: /Не вошло листов: 1/ });
    expect(screen.queryByText('Лист 9: конструкций нет')).toBeNull();
    await userEvent.click(skipped);
    expect(skipped).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('Лист 9: конструкций нет')).toBeInTheDocument();
    expect(row).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(row);
    expect(row).toHaveAttribute('aria-expanded', 'true');
    const link = screen.getByRole('link', { name: 'План · лист 1' });
    expect(link.getAttribute('href')).toContain('group=masonry%7C200%7C');
    expect(screen.queryByRole('link', { name: 'План · лист 6' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'ещё 2' }));
    expect(screen.getByRole('link', { name: 'План · лист 7' })).toBeInTheDocument();
  });

  it('устарело: предупреждение и пересчёт; ошибка расчёта названа', async () => {
    vi.mocked(client.readProjectVolumes).mockReturnValue(ok(volumes({ stale: true })));
    vi.mocked(client.computeProjectVolumes).mockImplementation(
      () => Promise.reject(new Error('сбой')) as never,
    );
    mount();
    expect(await screen.findByText('После расчёта листы менялись')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Пересчитать' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Расчёт не удался');
  });

  it('итог не загрузился - ошибка с повтором', { timeout: 15_000 }, async () => {
    vi.mocked(client.readProjectVolumes).mockImplementation(
      () => Promise.reject(new Error('сбой')) as never,
    );
    mount();
    // Сетевой сбой повторяется дважды, поэтому ждём дольше обычного.
    expect(
      await screen.findByText('Не удалось загрузить объёмы', undefined, { timeout: 8000 }),
    ).toBeInTheDocument();
  });
});
