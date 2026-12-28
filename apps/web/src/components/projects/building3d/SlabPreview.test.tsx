import type { CadSlabFloorRead, CadSlabPreviewRead } from '@quantor/api-client';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';

import { sheetPlaces } from '@/lib/cad/sheet-places';
import { testFloor, testFloors, testGroup, testSheet } from '@/lib/overview/test-floors';

import { BuildingChromeContext, type IBuildingChrome } from './shell/building-chrome';
import { SlabPreview } from './SlabPreview';

const viewer = vi.hoisted(() => ({
  setPlan: vi.fn(),
  setColors: vi.fn(),
  setStyle: vi.fn(),
  setExploded: vi.fn(),
  setMeasuring: vi.fn(),
  fit: vi.fn(),
  dispose: vi.fn(),
}));
vi.mock('@/lib/cad/building-viewer-scene', () => ({ createBuildingViewer: () => viewer }));
const upload = vi.hoisted(() => vi.fn());
vi.mock('./useSnapshotUpload', () => ({ useSnapshotUpload: upload }));
vi.mock('@/lib/cad/model-ifc-queries', () => ({ useModelIfcEnabled: () => false }));

const ring = [
  [0, 0],
  [10, 0],
  [10, 10],
  [0, 0],
];
const row = (floor: number): CadSlabFloorRead =>
  ({
    grid: '1',
    floor,
    view: `${floor + 10}.1`,
    top_mm: floor * 3000,
    thickness_mm: 200,
    net_area_m2: 50,
    volume_m3: 10,
    holes: 0,
  }) as unknown as CadSlabFloorRead;
const data = {
  revision_id: 'r1',
  inputs_sha256: 'a'.repeat(64),
  snapshot_sha256: 'b'.repeat(64),
  source_sha256: 'c'.repeat(64),
  floors: [row(1), row(2)],
  by_grid_m3: { '1': 20 },
  total_m3: 20,
  shapes_m: { '11.1': [[ring]], '12.1': [[ring]] },
  verticals_m: {},
  stairs: [],
  excluded: { '30.1': ['край плиты не подтверждён'] },
} as unknown as CadSlabPreviewRead;

const chrome: IBuildingChrome = {
  places: sheetPlaces(testFloors([testGroup([testFloor(2, [testSheet(11, 'review')])])])),
  progress: null,
  onOpenSheet: vi.fn(),
  masksUnverified: true,
  volumesHref: '/projects/p1/vor',
  picker: null,
  menu: null,
  snapshotOf: null,
};

const show = (floor: string | null) => {
  const actions = { onChange: vi.fn(), onOpen: vi.fn(), onCheck: vi.fn() };
  render(
    <BuildingChromeContext value={chrome}>
      <SlabPreview projectId="p1" data={data} grid="1" floor={floor} {...actions} />
    </BuildingChromeContext>,
  );
  return actions;
};
const floors = () => screen.getByRole('list', { name: 'Этажи' });

beforeEach(() => vi.clearAllMocks());

it('этажи сверху вниз с отметкой; значок состояния - только у найденного листа', () => {
  const { onChange } = show(null);
  const rows = within(floors()).getAllByRole('button');
  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent('2 этаж+6,000');
  expect(rows[1]).toHaveTextContent('1 этаж+3,000');
  expect(within(rows[0]!).getByRole('img', { name: 'Проверить' })).toBeInTheDocument();
  expect(within(rows[1]!).queryByRole('img')).toBeNull();
  expect(screen.getByText('Не проверено человеком')).toBeInTheDocument();
  fireEvent.click(rows[0]!);
  expect(onChange).toHaveBeenCalledWith('1', '2');
});

it('карточка этажа: объём, одна главная кнопка и сверка с соседним этажом', () => {
  const { onOpen, onCheck } = show('2');
  const card = within(screen.getByRole('complementary', { name: 'Карточка' }));
  expect(card.getByRole('heading', { name: '2 этаж' })).toBeInTheDocument();
  expect(card.getByText(/^10\s*м³$/)).toBeInTheDocument();
  fireEvent.click(card.getByRole('button', { name: 'Открыть план этажа' }));
  expect(onOpen).toHaveBeenCalledWith(12);
  fireEvent.click(card.getByRole('button', { name: 'Сверить с соседним этажом' }));
  expect(onCheck).toHaveBeenCalledWith(data.floors[1]);
});

it('непостроенные листы свёрнуты в одну строку и открываются', () => {
  const { onOpen } = show(null);
  fireEvent.click(screen.getByText('Не построено, 1'));
  const list = within(screen.getByRole('list', { name: 'Не построено' }));
  expect(list.getByText('край плиты не подтверждён')).toBeInTheDocument();
  fireEvent.click(list.getByRole('button'));
  expect(onOpen).toHaveBeenCalledWith(30);
});

it('панель под моделью: замер, конструкции, файлы', () => {
  show(null);
  const bar = within(screen.getByRole('toolbar', { name: 'Модель' }));
  fireEvent.click(bar.getByRole('button', { name: 'Измерить' }));
  expect(viewer.setMeasuring).toHaveBeenLastCalledWith(true);
  fireEvent.click(bar.getByRole('button', { name: 'Скачать модель' }));
  expect(screen.getByRole('button', { name: 'Скачать CSV' })).toBeInTheDocument();
  fireEvent.click(bar.getByRole('button', { name: 'Конструкции' }));
  expect(screen.getByRole('region', { name: 'Конструкции' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Скачать CSV' })).toBeNull();
});

it('снимок для главной - только с корпуса целиком', () => {
  show(null);
  expect(upload.mock.lastCall?.[1]).toEqual({ version: `slab:${'a'.repeat(64)}:1` });
  show('2');
  expect(upload.mock.lastCall?.[1]).toBeNull();
});
