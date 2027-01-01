import * as client from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { layer, polyline, product } from '@/lib/tender/fixtures';
import type { IBuildingCalcSelection } from '@/lib/tender/building-calc-layer';

import { BuildingViewer } from './BuildingViewer';

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readCadBuilding3D: vi.fn(),
  readCadJob: vi.fn(),
  readCadConstructions: vi.fn(),
  readMeta: vi.fn(),
  readTenderBuildingLayers: vi.fn(),
  readTenderCalcView: vi.fn(),
}));

const LINE: IBuildingCalcSelection = {
  floorKey: 'j1:0:0',
  calcId: 'c1',
  kind: 'polyline',
  id: 'L1',
  joint: null,
};

vi.mock('./BuildingViewerCanvas', () => ({
  BuildingViewerCanvas: ({
    calcShells,
    calcSelection,
    onCalcSelect,
    onClipsOverflow,
    calcContentsEverywhere,
  }: {
    calcShells: string;
    calcSelection: IBuildingCalcSelection | null;
    onCalcSelect: (next: IBuildingCalcSelection | null) => void;
    onClipsOverflow: (overflow: boolean) => void;
    calcContentsEverywhere: boolean;
  }) => (
    <div
      data-testid="canvas"
      data-shells={calcShells}
      data-picked={calcSelection?.id ?? ''}
      data-everywhere={String(calcContentsEverywhere)}
    >
      <button type="button" onClick={() => onClipsOverflow(true)}>
        перебор скоб
      </button>
      <button type="button" onClick={() => onCalcSelect(LINE)}>
        щелчок по лотку
      </button>
    </div>
  ),
}));

const floor = {
  job_id: 'j1',
  revision_id: 'r1',
  document_id: 'd1',
  page_index: 0,
  view: 0,
  label: '1 этаж',
  elevation_known: true,
  base_z_mm: 0,
  floor_z_mm: 0,
  floor_height_mm: 3000,
  floor_height_known: true,
  slab_thickness_mm: 200,
  slab_thickness_known: true,
  outline: [
    [0, 0],
    [1000, 0],
    [1000, 1000],
  ],
  outline_source: 'slab',
  bbox: null,
  corps: null,
  section: null,
  group_key: 'g',
  group_label: 'Корпус',
  offset_mm: [0, 0],
  alignment: 'reference',
  alignment_axes: [],
  alignment_message: null,
};

const onSelectionChange = vi.fn();

const mount = (group: string | null = null) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <BuildingViewer
        projectId="p1"
        selection={{ group, floor: 'j1:0:0', detail: false }}
        onSelectionChange={onSelectionChange}
        onOpenSheet={vi.fn()}
      />
    </QueryClientProvider>,
  );
};

/** Панель «Конструкции» под моделью; расчёты приходят после неё. */
const openLayers = async () => {
  fireEvent.click(await screen.findByRole('button', { name: 'Конструкции' }));
  await screen.findByRole('region', { name: 'Расчёты TENDER' });
};

const calcBoxes = () =>
  within(screen.getByRole('region', { name: 'Расчёты TENDER' })).getAllByRole('checkbox');

const calcBox = () =>
  within(screen.getByRole('region', { name: 'Расчёты TENDER' })).getByRole('checkbox');

/** Включить расчёт и дождаться его геометрии (по разделу «Потолок»). */
const enable = async () => {
  await openLayers();
  fireEvent.click(calcBox());
  await screen.findByRole('region', { name: 'Потолок' });
};

beforeEach(() => {
  onSelectionChange.mockReset();
  vi.mocked(client.readCadBuilding3D).mockResolvedValue({
    data: {
      floors: [floor],
      groups: [{ key: 'g', label: 'Корпус', floor_count: 1 }],
      warnings: [],
    },
  } as never);
  vi.mocked(client.readCadJob).mockResolvedValue({
    data: { job_id: 'j1', revision_id: 'r1', result_attempt: 1, pages: [] },
  } as never);
  vi.mocked(client.readCadConstructions).mockRejectedValue({
    detail: { code: 'CAD_WALLS_NOT_READY' },
  });
  vi.mocked(client.readMeta).mockResolvedValue({
    data: { features: { 'tender.exchange': true } },
  } as never);
  vi.mocked(client.readTenderBuildingLayers).mockResolvedValue({
    data: { layers: [{ ...layer({ title: 'ЭОМ' }), view_keys: ['r1:0:0'] }] },
  } as never);
  vi.mocked(client.readTenderCalcView).mockResolvedValue({
    data: {
      base_stale: false,
      polylines: [polyline({ id: 'L1', kind: 'tray', product: 'tray', floors: null })],
      elements: [],
      products: [product()],
      ceilings: [{ zone: 'МОП', slab_mm: 2800, low_mm: 2500, object_id: 'L1' }],
    },
  } as never);
});

afterEach(cleanup);

describe('Просмотрщик объекта: изделия расчётов', () => {
  it('«Показать внутри» включён по умолчанию и переключает оболочки', async () => {
    mount();
    await openLayers();
    const toggle = screen.getByRole('checkbox', { name: 'Показать внутри' });
    expect(toggle).toBeChecked();
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-shells', 'ghost');
    fireEvent.click(toggle);
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-shells', 'solid');
  });

  it('карточка: фокус на закрытии, повторный щелчок снимает, Esc - объект раньше этажа', async () => {
    mount();
    await enable();
    const pick = screen.getByRole('button', { name: 'щелчок по лотку' });
    fireEvent.click(pick);
    expect(screen.getByRole('dialog', { name: /Лоток лестничный/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Закрыть карточку' })).toHaveFocus();
    fireEvent.click(pick);
    expect(screen.queryByRole('dialog')).toBeNull();
    fireEvent.click(pick);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(onSelectionChange).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onSelectionChange).toHaveBeenCalledWith(expect.objectContaining({ floor: null }));
  });

  it('выключение расчёта снимает выбор, повторное включение его не возвращает', async () => {
    mount();
    await enable();
    fireEvent.click(screen.getByRole('button', { name: 'щелчок по лотку' }));
    fireEvent.click(calcBox());
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-picked', '');
    fireEvent.click(calcBox());
    await screen.findByRole('region', { name: 'Потолок' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('потолок: итог по зоне, строка выделяет объект', async () => {
    mount();
    await enable();
    const ceiling = screen.getByRole('region', { name: 'Потолок' });
    expect(ceiling).toHaveTextContent(/Сети занимают 300 мм под плитой/);
    expect(ceiling).toHaveTextContent(/не выше 2\s500 мм от пола/);
    fireEvent.click(screen.getByRole('button', { name: /ЭОМ\s*300 мм/ }));
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-picked', 'L1');
  });

  it('закрытие карточки возвращает фокус туда, откуда открыли', async () => {
    mount();
    await enable();
    const row = screen.getByRole('button', { name: /ЭОМ\s*300 мм/ });
    row.focus();
    fireEvent.click(row);
    const close = screen.getByRole('button', { name: 'Закрыть карточку' });
    expect(close).toHaveFocus();
    fireEvent.click(close);
    expect(row).toHaveFocus();
  });

  it('потолок: итога нет, пока не загружены все включённые расчёты этажа', async () => {
    vi.mocked(client.readTenderBuildingLayers).mockResolvedValue({
      data: {
        layers: [
          { ...layer({ title: 'ЭОМ' }), view_keys: ['r1:0:0'] },
          {
            ...layer({ calc_id: 'c2', version_id: 'v2', title: 'СС' }),
            view_keys: ['r1:0:0'],
          },
        ],
      },
    } as never);
    const ready = await client.readTenderCalcView({} as never);
    vi.mocked(client.readTenderCalcView)
      .mockResolvedValueOnce(ready as never)
      .mockReturnValueOnce(new Promise(() => undefined) as never);
    mount();
    await openLayers();
    for (const box of calcBoxes()) fireEvent.click(box);
    const ceiling = await screen.findByRole('region', { name: 'Потолок' });
    expect(ceiling).toHaveTextContent(/загружены не все/);
    expect(ceiling).not.toHaveTextContent(/Сети занимают/);
  });

  it('перебор держателей - сообщение над моделью', async () => {
    mount();
    await screen.findByTestId('canvas');
    expect(screen.queryByText(/Держатели не показаны/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'перебор скоб' }));
    expect(screen.getByText(/Держатели не показаны: их больше 40 000/)).toBeInTheDocument();
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-everywhere', 'false');
  });
});

describe('линия с этажами вне открытого корпуса', () => {
  /** Второй этаж линии - в другой группе: в открытом корпусе его нет. */
  const other = {
    ...floor,
    job_id: 'j2',
    page_index: 1,
    label: '-1 эт.',
    base_z_mm: -3000,
    floor_z_mm: -3000,
    group_key: 'none',
    group_label: 'Без корпуса',
  };
  const riser = (from: number) => ({
    base_stale: false,
    polylines: [
      polyline({
        id: 'L1',
        kind: 'cable',
        floors: null,
        pts: [
          [0, 0, from],
          [0, 0, from + 3000],
        ],
      }),
    ],
    elements: [],
    products: [],
    ceilings: [{ zone: 'МОП', slab_mm: 3000, low_mm: 2700 }],
  });
  const card = () => screen.getByTestId('building-calc-card');

  beforeEach(() => {
    vi.mocked(client.readTenderCalcView).mockReset();
    vi.mocked(client.readCadBuilding3D).mockResolvedValue({
      data: {
        floors: [floor, other],
        groups: [
          { key: 'g', label: 'Корпус', floor_count: 1 },
          { key: 'none', label: 'Без корпуса', floor_count: 1 },
        ],
        warnings: [],
      },
    } as never);
    vi.mocked(client.readTenderBuildingLayers).mockResolvedValue({
      data: { layers: [{ ...layer({ title: 'ЭОМ' }), view_keys: ['r1:0:0', 'r1:1:0'] }] },
    } as never);
  });

  const serve = (second: () => Promise<unknown>) =>
    vi
      .mocked(client.readTenderCalcView)
      .mockImplementation(((options: { path: { page_index: number } }) =>
        options.path.page_index === 0 ? Promise.resolve({ data: riser(0) }) : second()) as never);

  it('догружается только по выбору; сначала «считаем…», затем вся длина', async () => {
    let finish: (value: unknown) => void = () => undefined;
    serve(() => new Promise((resolve) => (finish = resolve)));
    mount('g');
    await enable();
    expect(client.readTenderCalcView).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: 'щелчок по лотку' }));
    expect(await within(card()).findAllByText('считаем…')).toHaveLength(2);
    finish({ data: riser(0) });
    expect(await within(card()).findByText('6 м')).toBeInTheDocument();
    expect(within(card()).getByText('−1, 1')).toBeInTheDocument();
    expect(client.readTenderCalcView).toHaveBeenCalledTimes(2);
  });

  it('сбой догрузки - пометка «показаны не все этажи»', async () => {
    serve(() => Promise.reject(new Error('нет сети')));
    mount('g');
    await enable();
    fireEvent.click(screen.getByRole('button', { name: 'щелчок по лотку' }));
    expect(await within(card()).findByText('3 м (показаны не все этажи)')).toBeInTheDocument();
  });
});

describe('«Рядом» в карточке', () => {
  beforeEach(() => {
    vi.mocked(client.readTenderCalcView).mockResolvedValue({
      data: {
        base_stale: false,
        polylines: [
          polyline({
            id: 'L1',
            kind: 'tray',
            floors: null,
            product: 'tray',
            contents: [{ product: 'tray', count: 1, mark: 'К4.РП1-3' }],
          }),
          polyline({ id: 'К4.РП1-3', kind: 'cable', floors: null }),
        ],
        elements: [],
        products: [product()],
        ceilings: [{ zone: 'МОП', slab_mm: 3000, low_mm: 2700 }],
      },
    } as never);
  });

  it('у лотка - его кабель; щелчок переходит к нему и обратно есть путь', async () => {
    mount('g');
    await enable();
    fireEvent.click(screen.getByRole('button', { name: 'щелчок по лотку' }));
    const near = await screen.findByRole('group', { name: 'Рядом' });
    fireEvent.click(within(near).getByRole('button', { name: 'К4.РП1-3' }));
    const back = await screen.findByRole('group', { name: 'Рядом' });
    expect(within(back).getByRole('button', { name: 'Лоток L1' })).toBeInTheDocument();
  });
});
