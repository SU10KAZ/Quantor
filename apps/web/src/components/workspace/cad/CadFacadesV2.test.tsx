import * as client from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState, type FC, type ReactElement } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { BuildingViewer } from '@/components/projects/building3d/BuildingViewer';
import { VorReadinessBar } from '@/components/volumes/VorReadinessBar';
import type { IArFloor } from '@/lib/cad/building-kinds';
import { facadeShells } from '@/lib/cad/facade-shell';
import {
  createFacadesPainter,
  FACADE_LAYER_STROKES,
  FACADE_LAYERS,
  type FacadeLayer,
  type IFacadePaintData,
} from '@/lib/cad/facades-painter';
import type { IFacadeElementRef } from '@/lib/cad/facades-v2';
import { filterVorFill, NO_VOR_FILTERS } from '@/lib/cad/vor-trace-queries';
import { vorFill } from '@/lib/volumes/fixtures';

import { CadFacadesPanel } from './CadFacadesPanel';
import {
  FACADE_BINDING,
  FACADE_ELEMENTS,
  FACADE_FLOOR,
  FACADE_LEGEND_ITEM,
  FACADE_TAKEOFF,
  facadesRead,
  facadeView,
} from './facades-v2-fixtures';

const session = vi.hoisted(() => ({ canWrite: true }));

vi.mock('@/lib/session', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useHasPermission: () => session.canWrite,
}));
vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readMeta: vi.fn(),
  readCadBuilding3D: vi.fn(),
  readCadFacades: vi.fn(),
  listCadFacadeLegend: vi.fn(),
  listCadFacadeBindings: vi.fn(),
  readCadFacadeTakeoff: vi.fn(),
  patchCadFacadeLegend: vi.fn(),
  reclassifyCadFacadeElement: vi.fn(),
}));
// WebGL в jsdom нет: подставка показывает, какие части фасада дошли до модели.
vi.mock('@/components/projects/building3d/BuildingViewerCanvas', () => ({
  BuildingViewerCanvas: ({ floors }: { floors: readonly IArFloor[] }) => (
    <div data-testid="canvas">
      {floors
        .flatMap((item) => item.facadeShells ?? [])
        .map(({ kind, candidate }) => `${kind}:${candidate ? 'кандидат' : 'принято'}`)
        .join(' ')}
    </div>
  ),
}));

const answer = (data: unknown) => ({ data }) as never;
const REFUSED = { detail: { code: 'FEATURE_DISABLED' } };

const renderWithQueries = (ui: ReactElement) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>);
};

interface IPanelProps {
  readonly data?: client.FacadesRead;
  readonly canEdit?: boolean;
}

const Panel: FC<IPanelProps> = ({ data = facadesRead(), canEdit }) => {
  const [layers, setLayers] = useState<ReadonlySet<FacadeLayer>>(new Set(FACADE_LAYERS));
  const [activeElement, setActiveElement] = useState<IFacadeElementRef | null>(null);
  return (
    <CadFacadesPanel
      status="ready"
      data={data}
      loadError={null}
      onReload={vi.fn()}
      starting={false}
      onStart={vi.fn()}
      deciding={false}
      onDecide={vi.fn()}
      actionError={null}
      activeViewId={null}
      onSelectView={vi.fn()}
      onPanelShown={vi.fn()}
      onOpenPage={vi.fn()}
      canEdit={canEdit}
      v2={{
        projectId: 'p1',
        layers,
        onLayers: setLayers,
        activeElement,
        onSelectElement: setActiveElement,
      }}
    />
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  session.canWrite = true;
  vi.mocked(client.listCadFacadeBindings).mockResolvedValue(answer([FACADE_BINDING]));
  vi.mocked(client.listCadFacadeLegend).mockResolvedValue(answer([FACADE_LEGEND_ITEM]));
  vi.mocked(client.readCadFacadeTakeoff).mockResolvedValue(answer(FACADE_TAKEOFF));
  vi.mocked(client.readCadFacades).mockResolvedValue(answer(facadesRead()));
  vi.mocked(client.patchCadFacadeLegend).mockResolvedValue(answer(FACADE_LEGEND_ITEM));
  vi.mocked(client.reclassifyCadFacadeElement).mockResolvedValue(answer(FACADE_ELEMENTS[0]));
});

describe('Вкладка «Фасады» с оболочкой', () => {
  it('вид: бейдж привязки, отклонение осей, грани и счётчики классов', async () => {
    renderWithQueries(<Panel />);
    const binding = await screen.findByTestId('facade-binding');
    expect(within(binding).getByText('Привязан')).toBeInTheDocument();
    expect(binding).toHaveTextContent('отклонение осей до 12 мм · граней: 2');
    expect(screen.getByTestId('facade-counts')).toHaveTextContent(
      'окна: 1 · витражи: 1 · балконы/лоджии: 1 · зоны облицовки: 2 · цоколь: 1 · пояски: 1',
    );
  });

  it('вкладки состава вида', async () => {
    const user = userEvent.setup();
    renderWithQueries(<Panel />);
    await screen.findByLabelText('Итоги площадей фасада');
    expect(screen.queryByTestId('facade-element')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Состав вида' }));
    const openings = screen.getByRole('table', { name: 'Окна и витражи вида' });
    expect(within(openings).getAllByTestId('facade-element')).toHaveLength(3);
    await user.click(screen.getByRole('button', { name: 'Облицовка и пояски' }));
    const finish = screen.getByRole('table', { name: 'Облицовка и пояски вида' });
    expect(within(finish).getAllByTestId('facade-element')).toHaveLength(4);
    await user.click(screen.getByRole('button', { name: 'Отметки и этажи' }));
    expect(screen.getByTestId('facade-floor')).toHaveTextContent('2 этаж');
    await user.click(screen.getByRole('button', { name: 'Площади (брутто/вычет/нетто)' }));
    const areas = screen.getByRole('table', { name: 'Площади вида' });
    expect(areas).toHaveTextContent('Зона облицовки, НВФ12019,5100,5');
  });

  it('слой листа выключается галочкой', async () => {
    const user = userEvent.setup();
    renderWithQueries(<Panel />);
    const toggle = screen.getByRole('checkbox', { name: 'Витражи' });
    expect(toggle).toBeChecked();
    await user.click(toggle);
    expect(toggle).not.toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Окна и двери' })).toBeChecked();
  });

  it('легенда: уходит только изменённый размер, образец принимается отдельно', async () => {
    const user = userEvent.setup();
    renderWithQueries(<Panel />);
    const save = screen.getByRole('button', { name: 'Сохранить: Серая панель' });
    expect(save).toBeDisabled();
    const field = screen.getByRole('textbox', { name: 'Толщина отделки, мм: Серая панель' });
    await user.type(field, '150');
    await user.click(save);
    expect(client.patchCadFacadeLegend).toHaveBeenCalledWith(
      expect.objectContaining({
        path: { project_id: 'p1', legend_item_id: 'l1' },
        body: { finish_thickness_mm: 150 },
      }),
    );
    const accept = screen.getByRole('button', { name: 'Принять: Серая панель' });
    await waitFor(() => expect(accept).toBeEnabled());
    await user.click(accept);
    expect(client.patchCadFacadeLegend).toHaveBeenLastCalledWith(
      expect.objectContaining({ body: { status: 'accepted' } }),
    );
  });

  it('переклассификация: окно становится витражом', async () => {
    const user = userEvent.setup();
    renderWithQueries(<Panel />);
    await user.selectOptions(screen.getByLabelText('Элемент'), 'w1');
    const kind = screen.getByLabelText('Класс элемента');
    expect(within(kind).getAllByRole('option')).toHaveLength(2);
    await user.selectOptions(kind, 'Витраж');
    await user.click(screen.getByRole('button', { name: 'Сохранить элемент' }));
    expect(client.reclassifyCadFacadeElement).toHaveBeenCalledWith(
      expect.objectContaining({
        path: { project_id: 'p1', view_id: 'a', element_id: 'w1' },
        body: { element_kind: 'curtain_wall' },
      }),
    );
  });

  it('без права записи - только просмотр', () => {
    session.canWrite = false;
    renderWithQueries(<Panel />);
    expect(screen.getByText(/Только просмотр/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Сохранить: Серая панель' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Исправить элемент' })).toBeNull();
  });

  it('canEdit={false}: действий нет и при праве записи, данные остаются', async () => {
    const user = userEvent.setup();
    const views = [
      facadeView({ status: 'candidate' }),
      facadeView({ id: 'b', seq: 1, title: 'Фасад Г-А' }),
    ];
    const actions = [
      'Разобрать заново',
      'Принять все (1)',
      'Принять: Фасад 1-8',
      'Отклонить: Фасад 1-8',
      'Вернуть в кандидаты: Фасад Г-А',
      'Сохранить: Серая панель',
      'Принять: Серая панель',
    ];
    const { unmount } = renderWithQueries(<Panel data={facadesRead({ views })} />);
    for (const name of actions) expect(screen.getByRole('button', { name })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Исправить элемент' })).toBeInTheDocument();
    unmount();

    renderWithQueries(<Panel data={facadesRead({ views })} canEdit={false} />);
    for (const name of actions) expect(screen.queryByRole('button', { name })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Исправить элемент' })).toBeNull();
    expect(screen.queryByRole('textbox')).toBeNull();

    const totals = await screen.findByLabelText('Итоги площадей фасада');
    expect(totals).toHaveTextContent('Нетто100,5 м²');
    expect(await screen.findByTestId('facade-binding')).toHaveTextContent('Привязан');
    expect(screen.getAllByTestId('facade-view')).toHaveLength(2);
    expect(screen.getByTestId('facade-legend-item')).toHaveTextContent('Толщина отделки');
    await user.click(screen.getAllByRole('button', { name: 'Состав вида' })[0]!);
    expect(screen.getAllByTestId('facade-element')).toHaveLength(3);
  });

  it('ведомость: итоги, «Неполно», «Конфликт», замечания и ссылка на ВОР', async () => {
    renderWithQueries(<Panel />);
    const totals = await screen.findByLabelText('Итоги площадей фасада');
    expect(totals).toHaveTextContent('Брутто120 м²');
    expect(totals).toHaveTextContent('Вычет проёмов19,5 м²');
    expect(totals).toHaveTextContent('Нетто100,5 м²');
    expect(totals).toHaveTextContent('Без отделки10 м²');
    const areas = within(screen.getByRole('region', { name: 'Площади фасадов' }));
    expect(areas.getByText('Неполно')).toBeInTheDocument();
    expect(areas.getByText('Конфликт')).toBeInTheDocument();
    expect(areas.getByText(/Не задана глубина откоса/)).toBeInTheDocument();
    expect(areas.getByRole('link', { name: 'Открыть связь с ВОР' })).toHaveAttribute(
      'href',
      '/projects/p1/vor?view=vor',
    );
  });

  it('отказ привязок и ведомости не закрывает список видов', async () => {
    vi.mocked(client.listCadFacadeBindings).mockRejectedValue(REFUSED);
    vi.mocked(client.readCadFacadeTakeoff).mockRejectedValue(REFUSED);
    renderWithQueries(<Panel />);
    expect(await screen.findByText(/Площади не посчитаны/)).toBeInTheDocument();
    expect(await screen.findByText(/Привязка к 3D не посчитана/)).toBeInTheDocument();
    expect(screen.getByText('Фасад 1-8')).toBeInTheDocument();
  });

  it('без данных v2 вкладка прежняя и лишних запросов нет', () => {
    const views = [facadeView({ elements_v2: undefined })];
    renderWithQueries(
      <Panel data={facadesRead({ views, legend_items: undefined, bindings: undefined })} />,
    );
    expect(screen.getByText('Окна и отметки')).toBeInTheDocument();
    expect(screen.queryByTestId('facade-counts')).toBeNull();
    expect(screen.queryByText('Легенда отделки')).toBeNull();
    expect(client.listCadFacadeBindings).not.toHaveBeenCalled();
    expect(client.readCadFacadeTakeoff).not.toHaveBeenCalled();
  });
});

describe('Слои фасада на листе', () => {
  const paint = (over: Partial<IFacadePaintData>) => {
    const strokes: { dash: number[]; width: number }[] = [];
    let dash: number[] = [];
    const record = (): void => {
      strokes.push({ dash, width: context.lineWidth });
    };
    const names = ['setTransform', 'save', 'restore', 'beginPath', 'rect', 'clip', 'scale'];
    const more = ['clearRect', 'fillRect', 'moveTo', 'lineTo', 'closePath', 'fill'];
    const context = {
      ...Object.fromEntries([...names, ...more].map((name) => [name, vi.fn()])),
      canvas: { width: 1000, height: 1000 },
      lineWidth: 0,
      setLineDash: (next: number[]) => {
        dash = next;
      },
      stroke: record,
      strokeRect: record,
    } as unknown as CanvasRenderingContext2D;
    const colors = { accepted: 'green', candidate: 'blue', rejected: 'gray', danger: 'red' };
    const data = { views: [facadeView()], colors, activeId: null, ...over };
    const placement = { x: 0, y: 0, width: 1000, height: 1000, rotation: 0 as const };
    createFacadesPainter(data, { clear: true }).paint(context, placement, 1, null);
    // Первой идёт рамка вида.
    return strokes.slice(1);
  };

  it.each(FACADE_LAYERS)('слой %s рисуется своим штрихом и толщиной', (layer) => {
    const { dash, width } = FACADE_LAYER_STROKES[layer];
    expect(paint({ layers: new Set([layer]) })).toEqual([{ dash: [...dash], width }]);
  });

  it('пары «штрих + толщина» не повторяются; выключенных слоёв нет', () => {
    const looks = FACADE_LAYERS.map((layer) => {
      const { dash, width } = FACADE_LAYER_STROKES[layer];
      return `${dash.join(' ')}|${width}`;
    });
    expect(new Set(looks).size).toBe(FACADE_LAYERS.length);
    expect(paint({ layers: new Set() })).toEqual([]);
  });

  it('выбранный элемент рисуется последним и толще', () => {
    const activeElement = { viewId: 'a', elementId: 'z1' };
    const strokes = paint({ layers: new Set(FACADE_LAYERS), activeElement });
    expect(strokes).toHaveLength(FACADE_LAYERS.length);
    expect(strokes.at(-1)?.width).toBe(Math.max(...strokes.map(({ width }) => width)));
    expect(strokes.at(-1)?.dash).toEqual([...FACADE_LAYER_STROKES.cladding_zones.dash]);
  });
});

describe('Фасадная оболочка в 3D', () => {
  const openLayers = async (v2: boolean) => {
    const user = userEvent.setup();
    vi.mocked(client.readMeta).mockResolvedValue(
      answer({ features: { 'cad.export': true, 'cad.facades_v2': v2 } }),
    );
    vi.mocked(client.readCadBuilding3D).mockResolvedValue(
      answer({
        floors: [FACADE_FLOOR],
        groups: [{ key: 'k9s3', label: 'К9 · С3', floor_count: 1 }],
        warnings: [],
      }),
    );
    renderWithQueries(
      <BuildingViewer
        projectId="p1"
        selection={{ group: null, floor: null, detail: false }}
        onSelectionChange={vi.fn()}
        onOpenSheet={vi.fn()}
      />,
    );
    await screen.findByTestId('canvas');
    await user.click(screen.getByRole('button', { name: 'Конструкции' }));
    return user;
  };

  it('слои включаются по одному; до первой галочки запросов нет', async () => {
    const user = await openLayers(true);
    const group = within(await screen.findByRole('region', { name: 'Фасадная оболочка' }));
    expect(group.getAllByRole('checkbox')).toHaveLength(5);
    expect(client.listCadFacadeBindings).not.toHaveBeenCalled();
    await user.click(group.getByRole('checkbox', { name: 'Облицовка фасада' }));
    const canvas = screen.getByTestId('canvas');
    await waitFor(() => expect(canvas).toHaveTextContent(/^facade_cladding:принято$/));
    await user.click(group.getByRole('checkbox', { name: 'Облицовка фасада' }));
    await user.click(group.getByRole('checkbox', { name: 'Окна фасада' }));
    await waitFor(() => expect(canvas).toHaveTextContent(/^facade_windows:кандидат$/));
  });

  it('без флага группы нет', async () => {
    await openLayers(false);
    await waitFor(() => expect(client.readMeta).toHaveBeenCalled());
    expect(screen.getByRole('region', { name: 'Показать' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Фасадная оболочка' })).toBeNull();
  });

  it('элемент ложится на грань и режется по высоте этажа; непривязанный вид не строится', () => {
    const zone = facadeShells([facadeView()], [FACADE_BINDING], [FACADE_FLOOR])
      .get('j1:0:0')
      ?.find(({ kind }) => kind === 'facade_cladding');
    expect(zone).toMatchObject({ candidate: false, bottomMm: 0, topMm: 3000 });
    expect(zone?.shell.slice(0, 2)).toEqual([
      [1000, 0],
      [6000, 0],
    ]);
    // Наружу - по нормали грани.
    expect(zone?.shell[2]?.[1]).toBeLessThan(0);
    const unlinked = { ...FACADE_BINDING, binding_status: 'unlinked' as const };
    expect(facadeShells([facadeView()], [unlinked], [FACADE_FLOOR]).size).toBe(0);
  });
});

describe('Фильтр ВОР', () => {
  const facade: client.VorObjectRead = {
    group_key: 'facade|cladding|nvf',
    title: 'Облицовка НВФ',
    kind: 'facade',
    quantities: [{ unit: 'm2', value: 100.5 }],
    incomplete: false,
    sources: [],
  };

  it('домен «Фасады» оставляет только фасадные объекты', async () => {
    const user = userEvent.setup();
    const onFilters = vi.fn();
    const fill = vorFill({ unlinked: [facade] });
    render(
      <VorReadinessBar
        readiness={null}
        failed={false}
        fill={fill}
        shown={fill}
        filters={NO_VOR_FILTERS}
        canExport={false}
        exporting={false}
        onFilters={onFilters}
        onExport={vi.fn()}
      />,
    );
    await user.selectOptions(screen.getByLabelText('Домен'), 'Фасады');
    const filters = { ...NO_VOR_FILTERS, domain: 'facade' as const };
    expect(onFilters).toHaveBeenCalledWith(filters);
    expect(filterVorFill(fill, filters)).toEqual({ items: [], unlinked: [facade] });
  });
});
