import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { CadPipelineSheetRead } from '@quantor/api-client';
import { cleanup, act, fireEvent, render, screen, within } from '@testing-library/react';
import { useState, useSyncExternalStore, type FC, type ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type * as Queries from '@/lib/queries';

import * as measureDraft from '@/components/workspace/useMeasureDraftEscape';
import { CadDraftsContext, useCadDraft } from '@/components/workspace/cad/cad-drafts';
import type { IWorkspaceSheetApproval } from '@/components/workspace/cad/types';
import { pipelineSheet } from '@/components/workspace/cad/pipeline-fixtures';
import * as planBusy from '@/components/workspace/sheet/plan-busy';
import type { ISheetCardsProps } from '@/components/workspace/sheet/SheetCards';
import { buildConstructionIndex, buildShapes } from '@/lib/cad/constructions';
import { construction } from '@/lib/cad/constructions-fixtures';
import { Camera } from '@/lib/viewer/camera';
import { useWorkspaceStore } from '@/store/workspace';

import WorkspaceRoute from './page';

const mocks = vi.hoisted(() => ({
  permissions: [] as string[],
  url: '',
  listeners: new Set<() => void>(),
  replace: vi.fn(),
  onPick: vi.fn(),
  documentName: null as string | null,
  pipelineSheets: [] as CadPipelineSheetRead[],
  pipelineSheet: null as CadPipelineSheetRead | null,
  pipelineSteps: [] as { readonly state: string }[],
  pipelinePending: false,
  pipelineError: false,
  approval: null as IWorkspaceSheetApproval | null,
  approvalPages: [] as number[],
  approvalMasks: [] as number[],
  control: null as { side: string } | null,
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mocks.replace }),
  useSearchParams: () => {
    const url = useSyncExternalStore(
      (listener) => {
        mocks.listeners.add(listener);
        return () => mocks.listeners.delete(listener);
      },
      () => mocks.url,
    );
    return new URLSearchParams(url);
  },
}));
vi.mock('@/lib/session', () => ({
  useHasPermission: (name: string) => mocks.permissions.includes(name),
}));
vi.mock('@/components/shell/AccountMenu', () => ({ AccountMenu: () => null }));

const idle = { mutate: vi.fn(), isPending: false };
vi.mock('@/lib/queries', async (importOriginal) => ({
  ...(await importOriginal<typeof Queries>()),
  useProject: () => ({ data: { name: 'Объект' } }),
  useRevision: () => ({ data: undefined }),
  useDocument: () => ({
    data: mocks.documentName === null ? undefined : { display_name: mocks.documentName },
  }),
  useSheets: () => ({
    data: {
      items: [0, 1].map((index) => ({
        id: `s${index}`,
        page_index: index,
        page_label: String(index + 1),
        region_count: 0,
        title: null,
      })),
    },
  }),
  useContentUrl: () => ({ data: undefined, isPending: false, isError: false }),
  useRegions: () => ({ data: undefined }),
  useFeatures: () => ({ 'cad.export': true, 'takeoff.manual': true }),
  useTakeoffItems: () => ({ data: [] }),
  useMeasurements: () => ({ data: [] }),
  useSheetQuantities: () => ({ data: undefined }),
  useScaleCalibrations: () => ({ data: [] }),
  useCreateCalibration: () => idle,
  useCreateTakeoffItem: () => ({
    isPending: false,
    mutate: (
      { geometryType }: { geometryType: string },
      options: { onSuccess: (item: unknown) => void },
    ) => options.onSuccess({ id: 't1', geometry_type: geometryType }),
  }),
  useArchiveTakeoffItem: () => idle,
  useRenameTakeoffItem: () => idle,
  useCreateMeasurement: () => idle,
  useUpdateMeasurement: () => idle,
  useDeleteMeasurement: () => idle,
}));
vi.mock('@/components/viewer/useDocumentBackend', () => ({
  useDocumentBackend: () => ({ backend: null, loading: false, errorCode: null }),
}));
vi.mock('@/components/viewer/usePageGeometry', () => ({
  usePageGeometry: () => ({ width: 1000, height: 1000 }),
}));
vi.mock('@/components/viewer/DrawingViewport', () => ({
  DEFAULT_LOOK: { mode: 'fill', thin: false, lens: false },
  DrawingViewport: () => <div data-testid="viewport" />,
}));
vi.mock('@/components/workspace/WorkspaceShell', () => ({
  WorkspaceShell: ({
    header,
    left,
    center,
    rightTitle,
    right,
    onCloseRight,
    footer,
  }: Record<'header' | 'left' | 'center' | 'rightTitle' | 'right' | 'footer', ReactNode> & {
    onCloseRight: () => void;
  }) => (
    <div>
      <div data-testid="slot-header">{header}</div>
      <div data-testid="slot-left">{left}</div>
      <div data-testid="slot-center">{center}</div>
      <div data-testid="slot-right">
        <button type="button" onClick={onCloseRight}>
          Закрыть панель
        </button>
        <span data-testid="slot-right-title">{rightTitle}</span>
        {right}
      </div>
      <div data-testid="slot-footer">{footer}</div>
    </div>
  ),
}));
vi.mock('@/components/workspace/sheet/SheetCards', () => ({
  SheetCards: ({ placement, onFix, onRemark }: ISheetCardsProps) => (
    <div data-testid={`cards-${placement}`}>
      <button type="button" onClick={() => onFix('constructions')}>
        Исправить выбранное
      </button>
      <button type="button" onClick={onRemark}>
        Замечание к выбранному
      </button>
    </div>
  ),
}));
vi.mock('@/components/workspace/cad/FloorCheck', () => ({
  useFloorCheck: () => mocks.control,
}));
vi.mock('@/components/workspace/cad/useSheetApproval', () => ({
  useSheetApproval: ({
    sheets,
    masks,
  }: {
    sheets: readonly CadPipelineSheetRead[];
    masks: ReadonlyMap<number, { has_masks: boolean }>;
  }) => {
    mocks.approvalPages = sheets.map((row) => row.page_index);
    mocks.approvalMasks = [...masks].filter(([, row]) => row.has_masks).map(([page]) => page);
    return mocks.approval;
  },
}));
vi.mock('@/components/workspace/cad/useWorkspaceCadPipeline', () => ({
  useWorkspaceCadPipeline: () => ({
    sheets: mocks.pipelineSheets,
    sheet: mocks.pipelineSheet,
    steps: mocks.pipelineSteps,
    isPending: mocks.pipelinePending,
    isError: mocks.pipelineError,
    startAutoZones: vi.fn(),
    startingZones: false,
    zonesError: null,
  }),
}));
vi.mock('@/components/workspace/cad/WorkspaceCadPipeline', () => ({
  openablePanels: () => [],
  WorkspaceCadPipeline: ({ canEdit }: { canEdit: boolean }) => (
    <p>обработка: {canEdit ? 'запуски' : 'чтение'}</p>
  ),
}));

const Heights: FC = () => {
  const [value, setValue] = useState('');
  useCadDraft('высоты листа', value !== '');
  return (
    <input aria-label="Высота" value={value} onChange={(event) => setValue(event.target.value)} />
  );
};
vi.mock('@/components/workspace/cad/WorkspaceCadSide', () => ({
  WorkspaceCadSide: ({
    edit,
    sideTab,
  }: {
    edit: { drafts: Map<string, string> | null; session: number };
    sideTab: string | null;
  }) => (
    <CadDraftsContext value={edit.drafts}>
      <p>раздел: {sideTab ?? 'по умолчанию'}</p>
      <Heights key={edit.session} />
    </CadDraftsContext>
  ),
}));

const CAD = {
  side: {
    state: 'ready',
    view: {
      mep: null,
      diagnostics: { page_index: -1 },
      remarks: null as null | {
        marking: boolean;
        markDisabledReason: string | null;
        draft: null;
        onMarkingChange: (marking: boolean) => void;
      },
    },
    zones: { drawing: false, shapeEdit: null, saving: false },
    constructions: null,
    viewLoading: false,
    monolith: null as unknown,
    convert: null,
    constructionCard: null,
  },
  bar: null as object | null,
  left: null,
  painter: null,
  pageOpacity: 1,
  beside: false,
  mask3d: null,
  floor3d: null,
  floor3dPending: null,
  viewParams: null,
  monolithSheetsByPageIndex: new Map<number, { mask_status: string; has_masks: boolean }>(),
  monolithJobActive: false,
  constructionPicker: {
    camera: new Camera(),
    page: { width: 1000, height: 1000 },
    index: buildConstructionIndex(
      buildShapes(
        [construction({ id: 'wall' })],
        { originX: 100, originY: 500, mmPerPt: 10 },
        { width: 1000, height: 1000 },
      ),
    ),
    onPick: mocks.onPick,
  },
};
vi.mock('@/components/workspace/cad/useWorkspaceCad', () => ({ useWorkspaceCad: () => CAD }));

const START = 'revision=r1&page=1&tabs=1%2C2&screen=cad&side=zones';
const goTo = (url: string) => {
  mocks.url = url.split('?')[1] ?? '';
  for (const listener of mocks.listeners) listener();
};

const mount = () => {
  const params = Object.assign(Promise.resolve({ projectId: 'p1' }), {
    status: 'fulfilled',
    value: { projectId: 'p1' },
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <WorkspaceRoute params={params} />
    </QueryClientProvider>,
  );
};

const button = (name: string) => screen.getByRole('button', { name });
const height = () => screen.queryByLabelText('Высота');
const page = () => new URLSearchParams(mocks.url).get('page');
const nextSheet = () => fireEvent.keyDown(document.body, { key: 'PageDown' });
const openMenu = () => fireEvent.click(button('Меню листа'));
const menuItem = (name: RegExp) => fireEvent.click(screen.getByRole('menuitem', { name }));
const type = () => fireEvent.change(height() as Element, { target: { value: '3200' } });
const click = (x: number, y: number) => {
  const viewport = screen.getByTestId('viewport');
  const at = { pointerId: 1, clientX: x, clientY: y, button: 0 };
  fireEvent.pointerDown(viewport, at);
  fireEvent.pointerUp(viewport, at);
};

const UNREVIEWED: IWorkspaceSheetApproval = {
  pending: false,
  reviewed: false,
  nextLabel: 'лист 2',
  block: null,
  hasOpenRemarks: false,
  error: null,
  justApproved: null,
  onApprove: vi.fn(),
  onNext: vi.fn(),
  onBack: vi.fn(),
  onOpenRemarks: vi.fn(),
};
/** Построенный вид листа на экране. */
const BAR = {
  diagnostics: null,
  views: [1],
  view: 1,
  onViewChange: vi.fn(),
  onFit: vi.fn(),
  notices: [],
  loading: false,
  geometryShown: true,
};

/** Узкий экран: `matches` меняется, как при повороте планшета. */
const stubWidth = (initial: boolean) => {
  let matches = initial;
  const listeners = new Set<() => void>();
  vi.stubGlobal('matchMedia', () => ({
    get matches() {
      return matches;
    },
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  }));
  return (next: boolean) =>
    act(() => {
      matches = next;
      for (const listener of listeners) listener();
    });
};

beforeEach(() => {
  mocks.approval = UNREVIEWED;
});
afterEach(() => vi.unstubAllGlobals());

const SHEET_PATHS: readonly (readonly [string, () => void])[] = [
  ['клавиша PageDown', () => nextSheet()],
  ['строка списка', () => fireEvent.click(screen.getByRole('button', { name: /^Лист 2/ }))],
  ['вкладка листа', () => fireEvent.click(screen.getByRole('tab', { name: /Лист 2/ }))],
];

describe('рабочая область: несохранённое и права режима «Правка»', () => {
  beforeEach(() => {
    HTMLElement.prototype.scrollIntoView = vi.fn();
    mocks.permissions = ['document.upload', 'takeoff.edit', 'scale.calibrate'];
    mocks.url = START;
    mocks.onPick.mockReset();
    mocks.replace.mockReset().mockImplementation(goTo);
    mocks.documentName = null;
    mocks.pipelineSheets.length = 0;
    mocks.pipelineSheet = null;
    mocks.pipelinePending = false;
    mocks.pipelineError = false;
    mocks.control = null;
    CAD.side.view.remarks = null;
    CAD.bar = BAR;
    CAD.monolithSheetsByPageIndex = new Map();
    useWorkspaceStore.setState({
      mode: 'cad',
      leftTab: 'documents',
      tool: 'pointer',
      rightCollapsed: true,
    });
  });

  describe.each(SHEET_PATHS)('смена листа: %s', (_name, leave) => {
    it('«Остаться»: лист, адрес и значение на месте', () => {
      mount();
      type();
      const url = mocks.url;
      leave();
      expect(screen.getByRole('dialog')).toHaveTextContent('высоты листа');
      fireEvent.click(button('Остаться в правке'));
      expect(mocks.url).toBe(url);
      expect(height()).toHaveValue('3200');
    });

    it('«Не сохранять»: лист сменён, поле начато заново', () => {
      mount();
      type();
      leave();
      fireEvent.click(button('Не сохранять'));
      expect(page()).toBe('2');
      expect(height()).toHaveValue('');
    });

    it('без черновика - сразу', () => {
      mount();
      leave();
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(page()).toBe('2');
    });
  });

  it('«Измерить» при несохранённом: «Остаться» оставляет лист, «Не сохранять» начинает обмер', () => {
    mount();
    type();
    // В правке обмера в полосе нет: сначала «Готово».
    expect(screen.queryByRole('button', { name: 'Измерить' })).toBeNull();
    fireEvent.click(button('Готово'));
    fireEvent.click(button('Остаться в правке'));
    expect(useWorkspaceStore.getState().mode).toBe('cad');
    expect(height()).toHaveValue('3200');

    fireEvent.click(button('Готово'));
    fireEvent.click(button('Не сохранять'));
    fireEvent.click(button('Измерить'));
    expect(useWorkspaceStore.getState().mode).toBe('sheets');
    expect(height()).toBeNull();
  });

  it('щелчок выбирает конструкцию, а при инструменте обмера только ставит точку', () => {
    mocks.url = 'revision=r1&page=1';
    useWorkspaceStore.setState({ leftTab: 'takeoff' });
    mount();
    click(300, 494);
    expect(mocks.onPick).toHaveBeenLastCalledWith('wall');
    mocks.onPick.mockReset();

    fireEvent.click(button('Площадь'));
    click(800, 800);
    click(300, 494);
    expect(mocks.onPick).not.toHaveBeenCalled();

    fireEvent.keyDown(document.body, { code: 'KeyH' });
    click(300, 494);
    fireEvent.click(button('Выбор'));
    click(800, 800);
    expect(mocks.onPick.mock.calls).toEqual([['wall'], [null]]);
  });

  it.each([
    ['контур зоны', () => vi.spyOn(planBusy, 'hasPlanDraft').mockReturnValue(true)],
    ['обмер', () => vi.spyOn(measureDraft, 'hasMeasureDraft').mockReturnValue(true)],
  ])('начат %s: стрелка лист не меняет, после отмены листает', (_name, start) => {
    const draft = start();
    mount();
    fireEvent.keyDown(document.body, { key: 'ArrowRight' });
    expect(page()).toBe('1');
    draft.mockRestore();
    fireEvent.keyDown(document.body, { key: 'ArrowRight' });
    expect(page()).toBe('2');
  });

  it('идёт сверка этажа: ни стрелка, ни PageDown лист не меняют', () => {
    mocks.control = { side: 'сверка этажа' };
    mount();
    expect(screen.getByText('сверка этажа')).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: 'ArrowRight' });
    nextSheet();
    expect(page()).toBe('1');
  });

  it('роль без права: вопроса показать негде, поэтому смена листа не задерживается', () => {
    mocks.permissions = [];
    mount();
    type();
    nextSheet();
    expect(page()).toBe('2');
  });

  const TOOLS = ['Счёт', 'Линия', 'Ломаная', 'Площадь'];

  it('без takeoff.edit и scale.calibrate инструментов обмера и «Новой строки» нет', () => {
    mocks.permissions = [];
    useWorkspaceStore.setState({ mode: 'sheets', leftTab: 'takeoff', tool: 'scale' });
    mount();
    for (const name of [...TOOLS, 'Новая строка']) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
    expect(screen.queryByRole('button', { name: /^Масштаб\./ })).toBeNull();
    expect(button('Выбор')).toBeInTheDocument();
    expect(screen.getByText('Строк обмера нет')).toBeInTheDocument();
  });

  it('с этими правами инструменты на месте', () => {
    mocks.url = 'revision=r1&page=1&screen=sheets';
    mount();
    for (const name of [...TOOLS, 'Новая строка']) {
      expect(button(name)).toBeInTheDocument();
    }
    expect(screen.getByRole('button', { name: /^Масштаб\./ })).toBeInTheDocument();
  });

  it.each([
    [['document.upload'], 1, 'запуски'],
    [[], 0, 'чтение'],
  ])('права %o доходят до решения по листу и окна обработки', (permissions, approve, run) => {
    mocks.permissions = permissions;
    mocks.url = 'revision=r1&page=1';
    mocks.pipelineSheets.push(pipelineSheet({ page_index: 0, state: 'review' }));
    mount();
    expect(screen.queryAllByRole('button', { name: 'Принять и дальше' })).toHaveLength(approve);
    openMenu();
    menuItem(/^Обработка листа/);
    expect(screen.getByText(`обработка: ${run}`)).toBeInTheDocument();
  });
});

describe('рабочая область: строка листа, решение и полоса под чертежом', () => {
  const PLAIN = 'revision=r1&page=1';

  beforeEach(() => {
    HTMLElement.prototype.scrollIntoView = vi.fn();
    mocks.permissions = ['document.upload', 'takeoff.edit', 'scale.calibrate'];
    mocks.url = PLAIN;
    mocks.replace.mockReset().mockImplementation(goTo);
    mocks.documentName = 'АР1.1.PDF';
    mocks.pipelineSheets.length = 0;
    mocks.pipelineSheet = null;
    mocks.pipelinePending = false;
    mocks.pipelineError = false;
    CAD.side.view.remarks = null;
    CAD.bar = BAR;
    CAD.monolithSheetsByPageIndex = new Map();
    useWorkspaceStore.setState({
      mode: 'cad',
      leftTab: 'documents',
      tool: 'pointer',
      rightCollapsed: true,
    });
  });

  const heading = () => screen.getByRole('heading', { level: 1 });

  it('название листа, под ним шифр без «.pdf»; за последний лист клавиша не уводит', () => {
    mount();
    expect(heading()).toHaveTextContent('Лист 1');
    expect(slot('header').getByText('АР1.1')).toBeInTheDocument();
    expect(slot('header').queryByText(/pdf/i)).toBeNull();
    fireEvent.keyDown(document.body, { key: 'PageUp' });
    expect(page()).toBe('1');
    nextSheet();
    expect(page()).toBe('2');
    expect(heading()).toHaveTextContent('Лист 2');
    nextSheet();
    expect(page()).toBe('2');
  });

  it('состояние открытого листа и «проверено N из M» - из конвейера', () => {
    mocks.pipelineSheets.push(pipelineSheet({ page_index: 0, state: 'review' }));
    mount();
    expect(slot('header').getByText('Проверить')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Проверить' })).toHaveTextContent('Лист 1');
    openMenu();
    expect(screen.getByText('Проверено 0 из 1')).toBeInTheDocument();
  });

  it('очередь приёмки одна: в неё идут все листы и строки КР', () => {
    mocks.pipelineSheets.push(
      pipelineSheet({ page_index: 0, state: 'review' }),
      pipelineSheet({ page_index: 1, state: 'review' }),
    );
    CAD.monolithSheetsByPageIndex = new Map([
      [0, { mask_status: 'failed', has_masks: false }],
      [1, { mask_status: 'ready', has_masks: true }],
    ]);
    mount();
    expect(mocks.approvalPages).toEqual([0, 1]);
    expect(mocks.approvalMasks).toEqual([1]);
    openMenu();
    expect(screen.getByText('Проверено 0 из 2')).toBeInTheDocument();
  });

  it('раздел из шифра документа - пометкой в списке', () => {
    mount();
    expect(slot('left').getAllByText('АР')).toHaveLength(2);
  });

  it('раздел по имени документа не определился - пометки нет, даже при маске КР', () => {
    mocks.documentName = 'План этажа.pdf';
    CAD.monolithSheetsByPageIndex = new Map([[0, { mask_status: 'ready', has_masks: true }]]);
    mount();
    expect(slot('left').queryByText('КР')).toBeNull();
  });

  const slot = (name: 'header' | 'left' | 'center') => within(screen.getByTestId(`slot-${name}`));

  it('решение - в строке листа, вид, обмер и правка - в полосе на чертеже', () => {
    mocks.pipelineSheets.push(pipelineSheet({ page_index: 0, state: 'review' }));
    mount();
    expect(slot('header').getByRole('heading', { level: 1 })).toBeInTheDocument();
    expect(slot('header').getByRole('button', { name: 'Принять и дальше' })).toBeInTheDocument();
    const strip = within(slot('center').getByRole('group', { name: 'Вид чертежа' }));
    for (const name of ['Уменьшить', 'Увеличить', 'Весь лист', 'Измерить', 'Исправить'])
      expect(strip.getByRole('button', { name })).toBeInTheDocument();
    expect(slot('center').queryByRole('button', { name: /Принять/ })).toBeNull();
  });

  it('обмер: строка листа остаётся, решения и карточки в нём нет', () => {
    mocks.pipelineSheets.push(pipelineSheet({ page_index: 0, state: 'review' }));
    useWorkspaceStore.setState({ mode: 'sheets', leftTab: 'takeoff' });
    mount();
    expect(heading()).toHaveTextContent('Лист 1');
    expect(screen.queryByRole('group', { name: 'Решение по листу' })).toBeNull();
    expect(screen.queryByTestId('cards-float')).toBeNull();
  });

  it('«Исправить» открывает панель, «Готово» и крестик её закрывают', () => {
    mount();
    const closed = () => useWorkspaceStore.getState().rightCollapsed;
    expect(closed()).toBe(true);
    expect(screen.getByTestId('cards-float')).toBeInTheDocument();
    fireEvent.click(button('Исправить'));
    expect(closed()).toBe(false);
    expect(screen.queryByTestId('cards-float')).toBeNull();
    fireEvent.click(button('Готово'));
    expect(closed()).toBe(true);
    fireEvent.click(button('Исправить'));
    fireEvent.click(button('Закрыть панель'));
    expect(closed()).toBe(true);
    expect(button('Исправить')).toBeInTheDocument();
  });

  it('с карточки: «Исправить» открывает раздел правки, «Замечание» - раздел без рамки', () => {
    const onMarkingChange = vi.fn();
    CAD.side.view.remarks = {
      marking: false,
      markDisabledReason: null,
      draft: null,
      onMarkingChange,
    };
    mocks.permissions = ['document.upload', 'cad.remark'];
    mount();
    fireEvent.click(button('Замечание к выбранному'));
    expect(screen.getByText('раздел: remarks')).toBeInTheDocument();
    expect(onMarkingChange).not.toHaveBeenCalled();
    fireEvent.click(button('Закрыть панель'));
    fireEvent.click(button('Исправить выбранное'));
    expect(screen.getByText('раздел: constructions')).toBeInTheDocument();
    expect(useWorkspaceStore.getState().rightCollapsed).toBe(false);
  });

  it('лист принят: главной кнопки нет, есть «Следующий лист»', () => {
    mocks.approval = { ...UNREVIEWED, reviewed: true };
    mocks.pipelineSheets.push(pipelineSheet({ page_index: 0, state: 'done' }));
    mount();
    expect(screen.queryByRole('button', { name: /Принять/ })).toBeNull();
    fireEvent.click(button('Следующий лист'));
    expect(UNREVIEWED.onNext).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['широкий экран: в строке листа', false, 'header'],
    ['телефон: в нижней полосе', true, 'footer'],
  ] as const)('план построен, упало после него - лист принимают; %s', (_name, phone, place) => {
    if (phone) stubWidth(true);
    mocks.pipelineSheets.push(pipelineSheet({ page_index: 0, state: 'failed' }));
    mount();
    const decision = within(screen.getByTestId(`slot-${place}`));
    expect(decision.getByRole('button', { name: 'Что случилось' })).toBeEnabled();
    fireEvent.click(decision.getByRole('button', { name: 'Принять и дальше' }));
    expect(UNREVIEWED.onApprove).toHaveBeenCalledTimes(1);
    vi.mocked(UNREVIEWED.onApprove).mockClear();
    fireEvent.click(decision.getByRole('button', { name: 'Что случилось' }));
    expect(screen.getByRole('dialog', { name: 'Обработка листа' })).toBeInTheDocument();
  });

  it('телефон: непосчитанный лист объясняет, почему кнопки расчёта нет', () => {
    stubWidth(true);
    mocks.approval = null;
    mount();
    expect(screen.queryByRole('button', { name: 'Посчитать лист' })).toBeNull();
    expect(screen.getByText('Расчёт листа запускают на широком экране')).toBeInTheDocument();
  });

  it('план не построен: на листе с ошибкой только «Что случилось»', () => {
    mocks.approval = null;
    mocks.pipelineSheets.push(pipelineSheet({ page_index: 0, state: 'failed' }));
    mount();
    expect(button('Что случилось')).toBeEnabled();
    expect(screen.queryByRole('button', { name: /Принять/ })).toBeNull();
  });

  it('полоса разделов проекта: «Листы» открыт и ведёт на тот же лист', () => {
    mount();
    const sections = within(screen.getByRole('navigation', { name: 'Разделы проекта' }));
    const sheets = sections.getByRole('link', { name: 'Листы' });
    expect(sheets).toHaveAttribute('aria-current', 'page');
    // Адрес того же листа: всё, что уже есть в строке запроса.
    expect(sheets).toHaveAttribute('href', `/projects/p1/workspace?${mocks.url}`);
    expect(mocks.url).toContain(PLAIN);
  });

  it('вкладки листов: открыто два - ряд есть', () => {
    mocks.url = `${PLAIN}&tabs=1%2C2`;
    mount();
    expect(screen.getByRole('tab', { name: /Лист 1/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /Лист 2/ })).toBeInTheDocument();
  });

  it('вкладки листов: открыт один - ряда нет', () => {
    mount();
    expect(screen.queryByRole('tab', { name: /Лист 1/ })).toBeNull();
    nextSheet();
    expect(page()).toBe('2');
    expect(screen.queryByRole('tab', { name: /Лист 2/ })).toBeNull();
  });

  it('инструменты обмера появляются по «Измерить» и уходят по «Готово»', () => {
    mount();
    for (const name of ['Выбор', 'Площадь'])
      expect(screen.queryByRole('button', { name })).toBeNull();
    expect(screen.queryByRole('tab', { name: 'Обмеры' })).toBeNull();
    fireEvent.click(button('Измерить'));
    for (const name of ['Выбор', 'Площадь']) expect(button(name)).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Обмеры' })).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(button('Готово'));
    expect(screen.queryByRole('button', { name: 'Площадь' })).toBeNull();
    expect(useWorkspaceStore.getState()).toMatchObject({ mode: 'cad', leftTab: 'documents' });
  });

  it('меню листа: по ширине, панорама и распознавание', () => {
    mount();
    openMenu();
    expect(screen.getByRole('menuitem', { name: 'По ширине' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Панорама' }));
    expect(button('Панорама')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Распознавание' }));
    expect(screen.getByRole('tab', { name: 'Распознавание' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });

  it('«Замечание» открывает раздел, включает отметку и из 3D переводит в «Рядом»', () => {
    const onMarkingChange = vi.fn();
    const onModeChange = vi.fn();
    mocks.permissions = ['cad.remark'];
    CAD.side.view.remarks = {
      marking: false,
      markDisabledReason: null,
      draft: null,
      onMarkingChange,
    };
    CAD.bar = { ...BAR, floor3d: { mode: '3d', onModeChange } };
    useWorkspaceStore.setState({ rightCollapsed: true });
    mount();
    fireEvent.click(button('Замечание'));
    expect(screen.getByText('раздел: remarks')).toBeInTheDocument();
    expect(onMarkingChange).toHaveBeenCalledWith(true);
    expect(onModeChange).toHaveBeenCalledWith('split');
    expect(useWorkspaceStore.getState().rightCollapsed).toBe(false);
  });

  it('отметка уже идёт: та же кнопка её отменяет и 3D не трогает', () => {
    const onMarkingChange = vi.fn();
    const onModeChange = vi.fn();
    mocks.permissions = ['cad.remark'];
    CAD.side.view.remarks = {
      marking: true,
      markDisabledReason: null,
      draft: null,
      onMarkingChange,
    };
    CAD.bar = { ...BAR, floor3d: { mode: '3d', onModeChange } };
    mount();
    fireEvent.click(button('Отменить отметку'));
    expect(onMarkingChange).toHaveBeenCalledWith(false);
    expect(onModeChange).not.toHaveBeenCalled();
  });

  it('без cad.remark кнопки «Замечание» над чертежом нет', () => {
    CAD.side.view.remarks = {
      marking: false,
      markDisabledReason: null,
      draft: null,
      onMarkingChange: vi.fn(),
    };
    mount();
    expect(heading()).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Замечание' })).toBeNull();
  });

  const STATUS_WORDS = /^(Проверить|Не посчитан|Ошибка|Считается|Принят|Прежний расчёт)$/;

  it.each([
    ['грузится', true, false],
    ['не прочитан', false, true],
  ])('конвейер %s: состояние листа не показано', (_name, pending, failed) => {
    mocks.pipelinePending = pending;
    mocks.pipelineError = failed;
    mount();
    expect(heading()).toBeInTheDocument();
    expect(slot('header').queryByText(STATUS_WORDS)).toBeNull();
  });

  it('конвейер прочитан, листа в нём нет - «Не посчитан»', () => {
    mount();
    expect(slot('header').getByText('Не посчитан')).toBeInTheDocument();
  });

  const showRun = (shown: string) => {
    const base = pipelineSheet({ page_index: 0, state: 'review' });
    const row = { ...base, convert: base.convert && { ...base.convert, job_id: 'latest' } };
    mocks.pipelineSheets.push(row);
    mocks.pipelineSheet = row;
    CAD.bar = { ...BAR, diagnostics: { job_id: shown } };
    mount();
  };

  it('на экране не последний расчёт листа - пометка рядом с состоянием', () => {
    showRun('old');
    expect(slot('header').getByText('Прежний расчёт')).toBeInTheDocument();
    expect(slot('header').getByText('Проверить')).toBeInTheDocument();
  });

  it('на экране последний прогон - состояние листа', () => {
    showRun('latest');
    expect(slot('header').getByText('Проверить')).toBeInTheDocument();
    expect(screen.queryByText('Прежний расчёт')).toBeNull();
  });

  it('в обмере прогона на экране нет - состояние листа', () => {
    useWorkspaceStore.setState({ mode: 'sheets' });
    showRun('old');
    expect(slot('header').getByText('Проверить')).toBeInTheDocument();
    expect(screen.queryByText('Прежний расчёт')).toBeNull();
  });

  const query = () => new URLSearchParams(mocks.url);

  it('режим без параметра в адресе дописывается в него', () => {
    mount();
    expect(query().get('screen')).toBe('cad');
    expect(query().get('revision')).toBe('r1');
  });

  it('обмер пишется в адрес, `tab` при этом убирается', () => {
    mocks.url = `${PLAIN}&screen=cad&tab=cad`;
    mount();
    expect(query().get('tab')).toBe('cad');
    fireEvent.click(button('Измерить'));
    expect(query().get('screen')).toBe('sheets');
    expect(query().has('tab')).toBe(false);
    fireEvent.click(button('Готово'));
    expect(query().get('screen')).toBe('cad');
  });

  it.each([
    ['sheets', 'cad'],
    ['cad', 'sheets'],
  ] as const)('режим восстанавливается из адреса: screen=%s', (screenParam, stored) => {
    useWorkspaceStore.setState({ mode: stored });
    mocks.url = `${PLAIN}&screen=${screenParam}`;
    mount();
    expect(useWorkspaceStore.getState().mode).toBe(screenParam);
    expect(query().get('screen')).toBe(screenParam);
  });
});

describe('ссылка «Новое на листе»', () => {
  const LINK = 'revision=r1&page=1&tab=cad&side=remarks&new=remark';
  const pane = () => useWorkspaceStore.getState().compactPane;
  const flag = () => new URLSearchParams(mocks.url).get('new');
  const mark = { marking: false, markDisabledReason: null, draft: null, onMarkingChange: vi.fn() };

  beforeEach(() => {
    HTMLElement.prototype.scrollIntoView = vi.fn();
    mark.onMarkingChange.mockReset();
    mocks.permissions = ['cad.remark'];
    mocks.url = LINK;
    mocks.replace.mockReset().mockImplementation(goTo);
    CAD.side.view.remarks = mark;
    CAD.bar = BAR;
    useWorkspaceStore.setState({
      mode: 'cad',
      leftTab: 'documents',
      compactPane: null,
      rightCollapsed: true,
    });
  });
  afterEach(() => {
    CAD.side.view.remarks = null;
    CAD.side.viewLoading = false;
    CAD.side.monolith = null;
    useWorkspaceStore.setState({ compactPane: null });
  });

  it('на узком открывает панель на «Замечаниях» один раз: листание и поворот её не возвращают', () => {
    const resize = stubWidth(true);
    mount();
    expect(pane()).toBe('right');
    expect(screen.getByText('раздел: remarks')).toBeInTheDocument();
    expect(flag()).toBeNull();
    expect(new URLSearchParams(mocks.url).get('side')).toBe('remarks');
    // Участок человек отмечает сам: лист может оказаться не тем.
    expect(mark.onMarkingChange).not.toHaveBeenCalled();

    act(() => useWorkspaceStore.getState().setCompactPane(null));
    nextSheet();
    expect(page()).toBe('2');
    resize(false);
    resize(true);
    expect(pane()).toBeNull();
  });

  it('ждёт данных листа; ушли с листа раньше - на другом панель не открывается', () => {
    const resize = stubWidth(true);
    CAD.side.viewLoading = true;
    mount();
    expect(pane()).toBeNull();
    expect(flag()).toBe('remark');
    nextSheet();
    expect(flag()).toBeNull();
    CAD.side.viewLoading = false;
    resize(false);
    resize(true);
    expect(pane()).toBeNull();
  });

  it('данные пришли - панель открывается', () => {
    stubWidth(true);
    CAD.side.viewLoading = true;
    mount();
    CAD.side.viewLoading = false;
    act(() => goTo(`?${mocks.url}&z=1`));
    expect(pane()).toBe('right');
    expect(flag()).toBeNull();
  });

  it('замену адреса затёрла другая: признак убирается повторно, закрытая панель не открывается', () => {
    stubWidth(true);
    mocks.replace.mockImplementation(() => undefined);
    mount();
    expect(pane()).toBe('right');
    act(() => useWorkspaceStore.getState().setCompactPane(null));
    mocks.replace.mockReset().mockImplementation(goTo);
    act(() => goTo(`?${LINK}&screen=cad`));
    expect(flag()).toBeNull();
    expect(pane()).toBeNull();
  });

  it('на широком открывает панель и убирает признак', () => {
    stubWidth(false);
    mount();
    expect(flag()).toBeNull();
    expect(useWorkspaceStore.getState().rightCollapsed).toBe(false);
    expect(screen.getByText('раздел: remarks')).toBeInTheDocument();
  });

  it('лист с масками КР: открыта «Проверка», комментарии там', () => {
    const resize = stubWidth(true);
    CAD.side.monolith = { sheet: { has_masks: true }, review: {} };
    mount();
    expect(pane()).toBe('right');
    expect(screen.getByText('раздел: review')).toBeInTheDocument();
    // На телефоне слово стоит один раз, на вкладке; широкой панели нужен заголовок.
    expect(screen.getByTestId('slot-right-title')).toBeEmptyDOMElement();
    resize(false);
    expect(screen.getByTestId('slot-right-title')).toHaveTextContent('Проверка');
  });
});

describe('луч над чертежом', () => {
  beforeEach(() => {
    HTMLElement.prototype.scrollIntoView = vi.fn();
    mocks.permissions = ['document.upload'];
    mocks.url = 'revision=r1&page=1&screen=cad';
    mocks.replace.mockReset().mockImplementation(goTo);
    CAD.bar = BAR;
    useWorkspaceStore.setState({ mode: 'cad', compactPane: null });
  });
  afterEach(() => {
    mocks.pipelineSteps = [];
    useWorkspaceStore.setState({ mode: 'cad', compactPane: null });
  });

  it('идёт, пока лист обрабатывается; в «Правке» и в очереди его нет', () => {
    mocks.pipelineSteps = [{ state: 'running' }];
    mount();
    expect(screen.getByTestId('scan-beam')).toBeInTheDocument();
    fireEvent.click(button('Исправить'));
    expect(screen.queryByTestId('scan-beam')).toBeNull();
    cleanup();
    mocks.pipelineSteps = [{ state: 'queued' }, { state: 'done' }];
    mount();
    expect(screen.queryByTestId('scan-beam')).toBeNull();
  });
});

describe('ссылка из ВОР: группа и раздел не переходят на другой лист', () => {
  const GROUP = 'revision=r1&page=1&tabs=1%2C2&screen=cad&side=zones&group=finish%7Cwall';
  const params = () => new URLSearchParams(mocks.url);

  beforeEach(() => {
    HTMLElement.prototype.scrollIntoView = vi.fn();
    mocks.permissions = [];
    mocks.replace.mockReset().mockImplementation(goTo);
    CAD.bar = BAR;
    useWorkspaceStore.setState({ mode: 'cad' });
  });

  it.each(SHEET_PATHS)('%s убирает `group` и `side`', (_name, leave) => {
    mocks.url = GROUP;
    mount();
    expect(params().get('side')).toBe('zones');
    leave();
    expect(page()).toBe('2');
    expect(params().get('group')).toBeNull();
    expect(params().get('side')).toBeNull();
  });

  it('без `group` раздел в адресе остаётся', () => {
    mocks.url = START;
    mount();
    nextSheet();
    expect(page()).toBe('2');
    expect(params().get('side')).toBe('zones');
  });
});
