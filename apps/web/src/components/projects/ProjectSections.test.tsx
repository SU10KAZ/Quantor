import * as client from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import * as queries from '@/lib/queries';

import { ProjectSections } from './ProjectSections';

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  listProjectDocuments: vi.fn(),
  listProjectRevisions: vi.fn(),
  listCadProjectRemarks: vi.fn(),
}));
vi.mock('@/lib/queries', async (importOriginal) => ({
  ...(await importOriginal<typeof queries>()),
  useFeatures: vi.fn(),
}));

const ok = (data: unknown) => Promise.resolve({ data }) as never;

const mount = (props: Partial<ComponentProps<typeof ProjectSections>> = {}) =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <ProjectSections projectId="p1" current="summary" {...props} />
    </QueryClientProvider>,
  );

const nav = () => screen.getByRole('navigation', { name: 'Разделы проекта' });

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(queries.useFeatures).mockReturnValue({ 'cad.export': true, 'model.import': true });
  vi.mocked(client.listProjectDocuments).mockReturnValue(
    ok({ items: [{ id: 'd1', document_kind: 'pdf', include_in_calc: true }], total: 1 }),
  );
  vi.mocked(client.listProjectRevisions).mockReturnValue(
    ok([
      {
        id: 'r1',
        document_id: 'd1',
        geometry_status: 'ready',
        sheet_count: 2,
        created_at: '2026-09-01T10:00:00Z',
      },
    ]),
  );
  vi.mocked(client.listCadProjectRemarks).mockReturnValue(
    ok({ items: [], counts: { open: 2, fixed: 1, closed: 4 } }),
  );
});

describe('разделы проекта', () => {
  it('без пропсов сами находят адрес «Листов» и число замечаний', async () => {
    mount();
    expect(await within(nav()).findByRole('link', { name: 'Листы' })).toHaveAttribute(
      'href',
      '/projects/p1/workspace?revision=r1',
    );
    expect(await within(nav()).findByRole('link', { name: /^Замечания\s*3$/ })).toBeInTheDocument();
    expect(within(nav()).getByRole('link', { name: 'Обзор' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(nav()).getAllByRole('link')).toHaveLength(5);
  });

  it('все режимы IFC используют один раздел здания', () => {
    vi.mocked(queries.useFeatures).mockReturnValue({ 'cad.export': true, 'cad.ifc_export': true });
    mount({ sheetsHref: '/sheet', current: 'building' });
    expect(within(nav()).queryByRole('link', { name: 'Проверка IFC' })).toBeNull();
    const link = within(nav()).getByRole('link', { name: 'Здание' });
    expect(link).toHaveAttribute('href', '/projects/p1/building3d');
    expect(link).toHaveAttribute('aria-current', 'page');
    expect(within(nav()).getByRole('link', { name: 'Обзор' })).not.toHaveAttribute('aria-current');
  });

  it('переданный адрес «Листов» сильнее: документы не запрашиваются', () => {
    mount({ sheetsHref: '/sheet' });
    expect(within(nav()).getByRole('link', { name: 'Листы' })).toHaveAttribute('href', '/sheet');
    expect(client.listProjectDocuments).not.toHaveBeenCalled();
  });

  it('незакрытых замечаний нет - числа нет', async () => {
    vi.mocked(client.listCadProjectRemarks).mockReturnValue(
      ok({ items: [], counts: { open: 0, fixed: 0, closed: 4 } }),
    );
    mount();
    await within(nav()).findByRole('link', { name: 'Листы' });
    expect(within(nav()).getByRole('link', { name: 'Замечания' })).toBeInTheDocument();
  });

  it('`sheetsHref={null}` - раздела «Листы» нет; без `current` ничего не подчёркнуто', () => {
    mount({ sheetsHref: null, current: undefined });
    expect(within(nav()).queryByRole('link', { name: 'Листы' })).toBeNull();
    for (const link of within(nav()).getAllByRole('link')) {
      expect(link).not.toHaveAttribute('aria-current');
    }
  });

  it('CAD выключен - замечания не запрашиваются и раздела нет', () => {
    vi.mocked(queries.useFeatures).mockReturnValue({});
    mount({ sheetsHref: null });
    expect(within(nav()).queryByRole('link', { name: /Замечания/ })).toBeNull();
    expect(client.listCadProjectRemarks).not.toHaveBeenCalled();
  });
});
