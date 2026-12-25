import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { useState, useSyncExternalStore, type FC, type ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type * as Queries from '@/lib/queries';

import { CadDraftsContext, useCadDraft } from '@/components/workspace/cad/cad-drafts';
import {
  EditModeToggle,
  type IEditModeToggleProps,
} from '@/components/workspace/cad/EditModeToggle';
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

const idle = { mutate: vi.fn(), isPending: false };
vi.mock('@/lib/queries', async (importOriginal) => ({
  ...(await importOriginal<typeof Queries>()),
  useProject: () => ({ data: { name: 'Объект' } }),
  useRevision: () => ({ data: undefined }),
  useDocument: () => ({ data: undefined }),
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
  DrawingViewport: () => <div data-testid="viewport" />,
}));
vi.mock('@/components/workspace/WorkspaceShell', () => ({
  WorkspaceShell: ({
    tabs,
    toolbar,
    left,
    center,
    right,
  }: Record<'tabs' | 'toolbar' | 'left' | 'center' | 'right', ReactNode>) => (
    <div>
      {tabs}
      {toolbar}
      {left}
      {center}
      {right}
    </div>
  ),
}));
vi.mock('@/components/workspace/cad/FloorCheck', () => ({ useFloorCheck: () => null }));
vi.mock('@/components/workspace/cad/useSheetApproval', () => ({
  useSheetApproval: () => ({ pending: false }),
}));
vi.mock('@/components/workspace/cad/useWorkspaceCadPipeline', () => ({
  useWorkspaceCadPipeline: () => ({
    sheets: [],
    sheet: null,
    startAutoZones: vi.fn(),
    startingZones: false,
    zonesError: null,
  }),
}));
vi.mock('@/components/workspace/cad/WorkspacePipelineBadge', () => ({
  WorkspacePipelineBadge: ({ canEdit }: { canEdit: boolean }) => (
    <p>обработка: {canEdit ? 'запуски' : 'чтение'}</p>
  ),
}));
vi.mock('@/components/workspace/cad/WorkspaceCadBar', () => ({
  WorkspaceCadBar: ({
    editMode,
    approval,
  }: {
    editMode: IEditModeToggleProps | null;
    approval: { canApprove?: boolean };
  }) => (
    <div>
      {editMode && <EditModeToggle {...editMode} />}
      <p>одобрение: {approval.canApprove ? 'есть' : 'нет'}</p>
    </div>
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
  }: {
    edit: { drafts: Map<string, string> | null; session: number };
  }) => (
    <CadDraftsContext value={edit.drafts}>
      <Heights key={edit.session} />
    </CadDraftsContext>
  ),
}));

const CAD = {
  side: {
    state: 'ready',
    view: { mep: null, diagnostics: { page_index: -1 } },
    zones: { drawing: false, shapeEdit: null, saving: false },
    constructions: null,
  },
  bar: {},
  left: null,
  painter: null,
  pageOpacity: 1,
  beside: false,
  mask3d: null,
  floor3d: null,
  floor3dPending: null,
  viewParams: null,
  openMask3d: null,
  monolithSheetsByPageIndex: new Map(),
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
const type = () => fireEvent.change(height() as Element, { target: { value: '3200' } });
const click = (x: number, y: number) => {
  const viewport = screen.getByTestId('viewport');
  const at = { pointerId: 1, clientX: x, clientY: y, button: 0 };
  fireEvent.pointerDown(viewport, at);
  fireEvent.pointerUp(viewport, at);
};

const SHEET_PATHS: readonly (readonly [string, () => void])[] = [
  ['стрелка «Следующий лист»', () => fireEvent.click(button('Следующий лист'))],
  ['вкладка листа', () => fireEvent.click(screen.getByRole('tab', { name: /Лист 2/ }))],
];

describe('рабочая область: несохранённое и права режима «Правка»', () => {
  beforeEach(() => {
    HTMLElement.prototype.scrollIntoView = vi.fn();
    mocks.permissions = ['document.upload', 'takeoff.edit', 'scale.calibrate'];
    mocks.url = START;
    mocks.onPick.mockReset();
    mocks.replace.mockReset().mockImplementation(goTo);
    useWorkspaceStore.setState({
      mode: 'cad',
      leftTab: 'documents',
      tool: 'pointer',
      rightCollapsed: false,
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

  it('«CAD» → «Листы»: «Остаться» оставляет режим, «Не сохранять» переключает', () => {
    mount();
    type();
    fireEvent.click(screen.getByRole('radio', { name: 'Листы' }));
    fireEvent.click(button('Остаться в правке'));
    expect(useWorkspaceStore.getState().mode).toBe('cad');
    expect(height()).toHaveValue('3200');

    fireEvent.click(screen.getByRole('radio', { name: 'Листы' }));
    fireEvent.click(button('Не сохранять'));
    expect(useWorkspaceStore.getState().mode).toBe('sheets');
    expect(height()).toBeNull();
  });

  it('щелчок выбирает конструкцию, а при инструменте обмера только ставит точку', () => {
    mount();
    click(300, 494);
    expect(mocks.onPick).toHaveBeenLastCalledWith('wall');
    mocks.onPick.mockReset();

    fireEvent.click(button('Площадь'));
    click(800, 800);
    click(300, 494);
    expect(mocks.onPick).not.toHaveBeenCalled();

    fireEvent.click(button('Панорама'));
    click(300, 494);
    fireEvent.click(button('Выбор'));
    click(800, 800);
    expect(mocks.onPick.mock.calls).toEqual([['wall'], [null]]);
  });

  it('роль без права: вопроса показать негде, поэтому смена листа не задерживается', () => {
    mocks.permissions = [];
    mount();
    type();
    fireEvent.click(button('Следующий лист'));
    expect(page()).toBe('2');
  });

  const TOOLS = ['Счёт', 'Линия', 'Ломаная', 'Площадь'];

  it('без takeoff.edit и scale.calibrate инструментов обмера и «Новой строки» нет', () => {
    mocks.permissions = [];
    useWorkspaceStore.setState({ mode: 'sheets', leftTab: 'takeoff', tool: 'scale' });
    mount();
    for (const name of [...TOOLS, 'Масштаб', 'Новая строка']) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
    expect(button('Выбор')).toBeInTheDocument();
    expect(screen.getByText('Строк обмера нет')).toBeInTheDocument();
  });

  it('с этими правами инструменты на месте', () => {
    useWorkspaceStore.setState({ mode: 'sheets', leftTab: 'takeoff' });
    mount();
    for (const name of [...TOOLS, 'Масштаб', 'Новая строка']) {
      expect(button(name)).toBeInTheDocument();
    }
  });

  it.each([
    [['document.upload'], 'есть', 'запуски'],
    [[], 'нет', 'чтение'],
  ])('права %o доходят до строки над чертежом и окна обработки', (permissions, approve, run) => {
    mocks.permissions = permissions;
    mount();
    expect(screen.getByText(`одобрение: ${approve}`)).toBeInTheDocument();
    expect(screen.getByText(`обработка: ${run}`)).toBeInTheDocument();
  });
});
