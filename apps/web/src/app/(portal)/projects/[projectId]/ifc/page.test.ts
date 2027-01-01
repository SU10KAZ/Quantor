import { expect, it, vi } from 'vitest';
import { redirect } from 'next/navigation';
import PreviousIfcPage from './page';
vi.mock('next/navigation', () => ({ redirect: vi.fn() }));
it.each([
  ['1', 'check=1'],
  ['0', 'download=ifc'],
])('возврат со старого адреса IFC в здание с параметрами проверки %s', async (check, mode) => {
  await PreviousIfcPage({
    params: Promise.resolve({ projectId: 'p1' }),
    searchParams: Promise.resolve({
      check,
      volume: 'kr1',
      frame: 'building',
      mode: 'model',
      status: 'returned',
      q: 'a & b',
      source: 'sheets',
    }),
  });
  expect(redirect).toHaveBeenLastCalledWith(
    '/projects/p1/building3d?' + mode + '&volume=kr1&frame=building&status=returned&q=a+%26+b',
  );
});
