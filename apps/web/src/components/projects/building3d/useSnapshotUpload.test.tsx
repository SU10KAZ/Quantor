import * as client from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { IBuildingViewer } from '@/lib/cad/building-viewer-scene';

import { BuildingChromeContext, type IBuildingChrome } from './shell/building-chrome';
import { useSnapshotUpload, type ISnapshotView } from './useSnapshotUpload';

const mocks = vi.hoisted(() => ({ canUpload: true }));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readCadBuildingSnapshot: vi.fn(),
  writeCadBuildingSnapshot: vi.fn(),
}));
vi.mock('@/lib/session', () => ({ useHasPermission: () => mocks.canUpload }));

const image = new Blob(['x'], { type: 'image/webp' });
const other = new Blob(['y'], { type: 'image/webp' });
const snapshot = vi.fn<IBuildingViewer['snapshot']>();
const viewer = { current: { snapshot } as unknown as IBuildingViewer };

const run = (snapshotOf: string | null, view: ISnapshotView | null, snapshotSpare = false) => {
  const chrome = { snapshotOf, snapshotSpare } as IBuildingChrome;
  return renderHook((shown: ISnapshotView | null) => useSnapshotUpload(viewer, shown), {
    initialProps: view,
    wrapper: ({ children }: { readonly children: ReactNode }) => (
      <QueryClientProvider client={new QueryClient()}>
        <BuildingChromeContext value={chrome}>{children}</BuildingChromeContext>
      </QueryClientProvider>
    ),
  });
};

const settle = async () => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(10_000);
  });
};

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  window.localStorage.clear();
  mocks.canUpload = true;
  snapshot.mockReset().mockResolvedValue(image);
  vi.mocked(client.writeCadBuildingSnapshot).mockResolvedValue({} as never);
});
afterEach(() => vi.useRealTimers());

const AR = { version: 'ar:1' };
const sent = () => vi.mocked(client.writeCadBuildingSnapshot).mock.calls.map(([call]) => call.body);

describe('отправка снимка модели', () => {
  it('та же картинка второй раз не уходит, изменившаяся - уходит', async () => {
    run('p1', AR);
    await settle();
    expect(client.writeCadBuildingSnapshot).toHaveBeenCalledWith(
      expect.objectContaining({
        path: { project_id: 'p1' },
        body: image,
        headers: { 'X-Quantor-Snapshot': 'kr-v1', 'Content-Type': 'image/webp' },
      }),
    );
    run('p1', { version: 'ar:2' });
    await settle();
    expect(sent()).toEqual([image]);
    snapshot.mockResolvedValue(other);
    run('p1', { version: 'ar:3' });
    await settle();
    expect(sent()).toEqual([image, other]);
  });

  it('не в исходном виде, не целиком или без права - не снимается', async () => {
    run(null, AR);
    run('p1', null);
    mocks.canUpload = false;
    run('p1', AR);
    await settle();
    expect(snapshot).not.toHaveBeenCalled();
    expect(client.writeCadBuildingSnapshot).not.toHaveBeenCalled();
  });

  it('неполная модель готовый снимок не заменяет', async () => {
    vi.mocked(client.readCadBuildingSnapshot).mockResolvedValue({ data: other } as never);
    run('p1', { version: 'kr:1', partial: true });
    // Модель АР из меню при модели по листам КР - тоже только на пустое место.
    run('p1', AR, true);
    await settle();
    expect(client.readCadBuildingSnapshot).toHaveBeenCalledTimes(2);
    expect(sent()).toEqual([]);
  });

  it('выбор сняли, модель та же - заново не рисуется', async () => {
    const { rerender } = run('p1', AR);
    await settle();
    rerender(null);
    rerender({ ...AR });
    await settle();
    expect(snapshot).toHaveBeenCalledTimes(1);
  });

  it('снимка ещё нет - годится и неполная модель, полная её потом заменит', async () => {
    vi.mocked(client.readCadBuildingSnapshot).mockRejectedValue({
      detail: { code: 'BUILDING_SNAPSHOT_NOT_FOUND' },
    });
    run('p1', { version: 'kr:1', partial: true });
    await settle();
    snapshot.mockResolvedValue(other);
    run('p1', { version: 'kr:2' });
    await settle();
    expect(sent()).toEqual([image, other]);
  });

  it('неизвестно, есть ли снимок, - неполная модель не отправляется', async () => {
    vi.mocked(client.readCadBuildingSnapshot).mockRejectedValue(new Error('сеть'));
    run('p1', { version: 'kr:1', partial: true });
    await settle();
    expect(sent()).toEqual([]);
  });

  it('сцена не отдала кадр - просьба повторяется, но не бесконечно', async () => {
    snapshot.mockResolvedValueOnce(null);
    run('p1', AR);
    await settle();
    expect(sent()).toEqual([image]);
    snapshot.mockReset().mockResolvedValue(null);
    run('p1', { version: 'ar:2' });
    await settle();
    await settle();
    expect(snapshot).toHaveBeenCalledTimes(3);
  });

  it('отказ сервера не повторяется по кругу и не запоминается как отправленный', async () => {
    vi.mocked(client.writeCadBuildingSnapshot).mockRejectedValue(new Error('413'));
    run('p1', AR);
    await settle();
    expect(client.writeCadBuildingSnapshot).toHaveBeenCalledTimes(1);
    expect(window.localStorage.getItem('quantor.building-snapshot.kr-v1.p1')).toBeNull();
    run('p1', AR);
    await settle();
    expect(client.writeCadBuildingSnapshot).toHaveBeenCalledTimes(2);
  });
});
