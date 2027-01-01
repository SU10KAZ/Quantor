import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { ISheetSource } from '@/lib/cad/sheet-building';

import { ProjectIfc } from './ProjectIfc';

const mocks = vi.hoisted(() => ({
  masks: vi.fn(),
  refetch: vi.fn(),
  retry: vi.fn(),
  open: vi.fn(),
  status: vi.fn(),
  failed: false,
}));

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
vi.mock('@/components/shell/TopBar', () => ({ TopBar: () => null }));
vi.mock('@/lib/queries', () => ({
  useProject: () => ({}),
  useMeta: () => ({}),
  useFeatures: () => ({ 'cad.export': true, 'cad.ifc_export': true }),
}));
vi.mock('@/lib/session', () => ({ useHasPermission: () => true }));
vi.mock('@/lib/overview/use-open-sheet', () => ({
  useOpenSheet: () => ({ open: mocks.open, pending: null }),
}));
vi.mock('@/lib/overview/queries', () => ({
  useProjectFloors: () => ({
    data: {
      sheets_done: 1,
      groups: [],
      unknown_floor: ['ar', 'kr1', 'kr2'].map((revision_id) => ({
        revision_id,
        title: 'Лист ' + revision_id,
        page_index: 0,
        state: 'review',
      })),
    },
  }),
}));
vi.mock('@/lib/cad/useBuildingMasks', () => ({ useBuildingMasks: mocks.masks }));
vi.mock('@/lib/cad/sheet-building-queries', () => ({
  useSheetBuilding: (_project: string, sources: readonly ISheetSource[]) =>
    sources.map((source) => ({
      source,
      loading: false,
      error: mocks.failed ? new Error('Ошибка сборки') : null,
      retry: mocks.retry,
      volume: mocks.failed
        ? null
        : {
            revisionId: source.revisionId,
            storeys: [
              { frame: 'building', gaps: [] },
              { frame: 'volume', gaps: [] },
            ],
            notBuilt: [],
            omitted: [],
          },
    })),
}));
vi.mock('@/lib/cad/mask-ifc-queries', () => ({
  useDownloadMaskIfcReport: () => ({
    isPending: false,
    error: null,
    mutate: vi.fn(),
    reset: vi.fn(),
  }),
  useMaskIfc: mocks.status,
  useCreateMaskIfc: () => ({ error: null }),
  useDownloadMaskIfc: () => ({ error: null }),
  isMaskIfcActive: () => false,
}));

const sources = ['kr1', 'kr2'].map((revision_id, index) => ({
  revision_id,
  filename: revision_id + '.pdf',
  job_id: 'job-' + revision_id,
  sheets: [{ id: revision_id, revision_id, page_index: index + 1, has_masks: true }],
}));

beforeEach(() => {
  vi.clearAllMocks();
  mocks.failed = false;
  mocks.status.mockReturnValue({ error: null });
  mocks.masks.mockReturnValue({ data: { sources }, refetch: mocks.refetch });
  window.history.replaceState(null, '', '/projects/p/building3d?download=ifc');
});

afterEach(() => {
  window.history.replaceState(null, '', '/');
});

async function visit(query: string) {
  window.history.replaceState(null, '', '/projects/p/building3d?download=ifc&' + query);
  await act(async () => {
    render(<ProjectIfc projectId="p" checking={new URLSearchParams(query).get('check') === '1'} />);
  });
}

it.each([
  [false, 'Готово', 'Доступна в панели тома'],
  [true, 'Требуется проверка', 'Пока недоступна'],
] as const)(
  'показывает три этапа подготовки IFC (ошибка сборки — %s)',
  (failed, contours, availability) => {
    mocks.failed = failed;
    render(<ProjectIfc projectId="p" />);
    const steps = screen.getByRole('list', { name: 'Этапы подготовки IFC' });
    expect(steps).toBeVisible();
    const items = within(steps).getAllByRole('listitem');
    expect(items).toHaveLength(3);
    expect(items[0]).toHaveTextContent('Контуры КР');
    expect(items[0]).toHaveTextContent(contours);
    expect(items[1]).toHaveTextContent('Проверка листов');
    expect(items[1]).toHaveTextContent('Принято 0 из 1');
    expect(items[2]).toHaveTextContent('Выгрузка IFC');
    expect(items[2]).toHaveTextContent(availability);
  },
);

it('старая ссылка mode=model открывает выбранный том КР и его систему координат', async () => {
  await visit('mode=model&volume=kr2&frame=volume');
  expect(screen.getByRole('combobox', { name: 'Том КР' })).toHaveValue('kr2');
  expect(mocks.status).toHaveBeenLastCalledWith('p', 'kr2', 'volume');
  expect(screen.getByRole('link', { name: /Проверить том в 3D/ })).toHaveAttribute(
    'href',
    '/projects/p/building3d?source=masks&volume=kr2&frame=volume',
  );
  expect(screen.queryByText('Модель здания')).toBeNull();
});

it('после загрузки меняет систему координат, а при смене тома обновляет замечания и проверку', () => {
  mocks.masks.mockReturnValueOnce({ isPending: true });
  const view = render(<ProjectIfc projectId="p" />);
  expect(screen.getByRole('status')).toHaveTextContent('Загружаем тома КР');
  view.rerender(<ProjectIfc projectId="p" />);
  expect(screen.getByRole('button', { name: 'Подготовить IFC' })).toBeEnabled();
  expect(screen.getByText('Лист kr1')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Система координат'), { target: { value: 'volume' } });
  expect(mocks.status).toHaveBeenLastCalledWith('p', 'kr1', 'volume');
  fireEvent.change(screen.getByLabelText('Том КР'), { target: { value: 'kr2' } });
  expect(mocks.status).toHaveBeenLastCalledWith('p', 'kr2', 'building');
  expect(screen.queryByText('Лист kr1')).toBeNull();
  expect(screen.queryByText('Лист ar')).toBeNull();
  expect(screen.getByText('Лист kr2')).toBeInTheDocument();
  expect(screen.getByText('Принято 0 из 1 листов КР')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Проверить лист 2/ }));
  expect(mocks.open).toHaveBeenCalledWith(expect.objectContaining({ revision_id: 'kr2' }));
});

it('без томов предлагает обновить список и не открывает выгрузку', () => {
  mocks.masks.mockReturnValue({ data: { sources: [] }, refetch: mocks.refetch });
  render(<ProjectIfc projectId="p" />);
  expect(screen.getByRole('status')).toHaveTextContent('Пока нет томов КР');
  expect(screen.getByRole('link', { name: 'Открыть обзор' })).toHaveAttribute(
    'href',
    '/projects/p',
  );
  expect(screen.queryByText(/Подготовить IFC/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Обновить список томов' }));
  expect(mocks.refetch).toHaveBeenCalledOnce();
});

it('при ошибке списка повторяет загрузку томов КР', () => {
  mocks.masks.mockReturnValue({ isError: true, refetch: mocks.refetch });
  render(<ProjectIfc projectId="p" />);
  expect(screen.getByRole('alert')).toHaveTextContent('Не удалось загрузить тома КР');
  fireEvent.click(screen.getByRole('button', { name: 'Повторить' }));
  expect(mocks.refetch).toHaveBeenCalledOnce();
  expect(mocks.status).not.toHaveBeenCalled();
});

it('при ошибке сборки повторяет запрос тома без подмены модели', () => {
  mocks.failed = true;
  render(<ProjectIfc projectId="p" />);
  expect(screen.getByRole('alert')).toHaveTextContent('Не удалось собрать том КР');
  expect(screen.queryByText(/Подготовить IFC/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Повторить' }));
  expect(mocks.retry).toHaveBeenCalledOnce();
});

it('check=1 открывает очередь проверки даже со старым mode=model', async () => {
  await visit('mode=model&check=1');
  expect(screen.getByRole('region', { name: 'Очередь проверки IFC' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Проверить лист 2/ }));
  expect(mocks.open).toHaveBeenCalledWith(expect.objectContaining({ revision_id: 'kr2' }));
  expect(mocks.status).not.toHaveBeenCalled();
});

it('ссылка на снятый том не предлагает экспорт другого тома', async () => {
  await visit('volume=removed');
  expect(screen.getByRole('alert')).toHaveTextContent('Том КР больше недоступен');
  expect(mocks.status).not.toHaveBeenCalled();
});
it('проверка выбранного тома не смешивает листы разных публикаций', async () => {
  await visit('check=1&volume=kr2');
  expect(screen.getByRole('button', { name: /Проверить лист 2/ })).toBeVisible();
  expect(screen.queryByRole('button', { name: /Проверить лист 1/ })).toBeNull();
});

it('для первого тома записывает фактическую систему в ссылки здания, сохраняя фильтры', async () => {
  await visit('q=5#sheet-x');
  expect(location.search).toContain('volume=kr1&frame=building');
  expect(location.search).toContain('q=5');
  expect(location.hash).toBe('#sheet-x');
});
