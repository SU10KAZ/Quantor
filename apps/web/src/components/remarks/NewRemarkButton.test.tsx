import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type * as NextReview from '@/lib/cad/next-review';
import type * as Queries from '@/lib/queries';

import { NewRemarkButton } from './NewRemarkButton';

const mocks = vi.hoisted(() => ({
  permissions: [] as string[],
  push: vi.fn(),
  find: vi.fn(),
}));

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: mocks.push }) }));
vi.mock('@/lib/session', () => ({
  useHasPermission: (name: string) => mocks.permissions.includes(name),
}));
vi.mock('@/lib/cad/next-review', async (importOriginal) => ({
  ...(await importOriginal<typeof NextReview>()),
  findNextReviewHref: mocks.find,
}));
vi.mock('@/lib/cad/queue-queries', () => ({
  useCadSummary: () => ({ data: { documents: [] }, isPending: false }),
}));
vi.mock('@/lib/queries', async (importOriginal) => ({
  ...(await importOriginal<typeof Queries>()),
  useProjectDocuments: () => ({
    data: { items: [{ id: 'd1', document_kind: 'pdf', include_in_calc: true }] },
  }),
  useProjectRevisions: () => ({
    byDocument: new Map([
      [
        'd1',
        {
          items: [{ id: 'r1', geometry_status: 'ready', sheet_count: 5, created_at: '2026-12-01' }],
        },
      ],
    ]),
  }),
}));

const mount = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <NewRemarkButton projectId="p1" />
    </QueryClientProvider>,
  );

/** Поиск листа, который тест заканчивает сам. */
const deferredSearch = () => {
  let resolve: (href: string) => void = () => undefined;
  mocks.find.mockReturnValue(
    new Promise<string>((done) => {
      resolve = done;
    }),
  );
  return (href: string) => act(async () => resolve(href));
};

const button = () => screen.queryByRole('button', { name: 'Новое на листе' });

describe('NewRemarkButton', () => {
  beforeEach(() => {
    mocks.permissions = ['cad.remark'];
    mocks.push.mockReset();
    mocks.find.mockReset();
  });

  it('без права cad.remark не рисуется', () => {
    mocks.permissions = ['document.upload'];
    const { container } = mount();
    expect(button()).toBeNull();
    expect(container).toBeEmptyDOMElement();
  });

  it('открывает найденный лист с разделом замечаний', async () => {
    const found = deferredSearch();
    mount();
    fireEvent.click(button() as HTMLElement);
    await found('/projects/p1/workspace?revision=r1');
    expect(mocks.push).toHaveBeenCalledWith(
      '/projects/p1/workspace?revision=r1&side=remarks&new=remark',
    );
  });

  it('пока лист искали, компонент сняли - на лист не уводим', async () => {
    const found = deferredSearch();
    const { unmount } = mount();
    fireEvent.click(button() as HTMLElement);
    expect(mocks.find).toHaveBeenCalledTimes(1);
    unmount();
    await found('/projects/p1/workspace?revision=r1');
    expect(mocks.push).not.toHaveBeenCalled();
  });
});
