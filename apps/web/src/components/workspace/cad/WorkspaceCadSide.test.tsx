import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { diagnostics } from '@/components/cad/viewer/fixtures';
import { construction } from '@/lib/cad/constructions-fixtures';

const mocks = vi.hoisted(() => ({ detail: vi.fn(), permissions: [] as string[] }));

vi.mock('@/lib/session', () => ({
  useHasPermission: (name: string) => mocks.permissions.includes(name),
}));

vi.mock('@/components/cad/CadJobDetail', () => ({
  CadJobDetail: (props: { jobId: string; selectedPage: number | null }) => {
    mocks.detail(props);
    return <p>ход задания {props.jobId}</p>;
  },
}));
vi.mock('@/components/cad/CadJobList', () => ({
  CadJobList: (props: { selectedJobId: string | null; onSelect: (id: string) => void }) => (
    <button type="button" onClick={() => props.onSelect('j9')}>
      список заданий, выбрано {props.selectedJobId ?? 'ничего'}
    </button>
  ),
}));
vi.mock('@/components/cad/CadResult', () => ({
  CadResult: (props: { attempt: number }) => <p>результат попытки {props.attempt}</p>,
}));
vi.mock('@/components/cad/viewer/CadRemarksPanel', () => ({
  CadRemarksPanel: () => <p>панель замечаний</p>,
}));
vi.mock('@/components/cad/viewer/CadZonesPanel', () => ({
  CadZonesPanel: () => <p>панель зон</p>,
}));
vi.mock('@/components/cad/viewer/CadFilesSection', () => ({
  CadFilesSection: () => <p>панель файлов</p>,
}));
vi.mock('@/components/cad/mep/CadMepPanel', () => ({
  CadMepPanel: (props: { risers?: ReactNode }) => (
    <div>
      <p>панель трасс</p>
      {props.risers}
    </div>
  ),
}));
vi.mock('@/components/cad/risers/CadRisersPanel', () => ({
  CadRisersPanel: (props: { parent: { jobId: string } }) => (
    <p>реестр стояков {props.parent.jobId}</p>
  ),
}));
vi.mock('@/components/cad/MonolithLaunch', () => ({
  MonolithLaunch: (props: {
    sheetVersion?: { built?: string | null } | null;
    canEdit?: boolean;
  }) => (
    <p>
      запуск КР,{' '}
      {props.sheetVersion === undefined ? 'версия тома' : `лист ${props.sheetVersion?.built}`}
      {props.canEdit === false ? ', без кнопки' : ''}
    </p>
  ),
}));
vi.mock('./CadStylePanel', () => ({ CadStylePanel: () => <p>панель профиля</p> }));
// Фасады читают сервер; раздел проверяют CadFacadesPanel.test.tsx и CadFacadesV2.test.tsx.
vi.mock('./CadFacadesPanel', () => ({
  CadFacadesPanel: (props: { canEdit?: boolean }) => (
    <p>панель фасадов{props.canEdit === false ? ', без правки' : ''}</p>
  ),
}));
// Кровля читает сервер; её раздел проверяет RoofPanel.test.tsx.
vi.mock('@/components/cad/roof/RoofPanel', async () => {
  const { useState } = await import('react');
  return {
    // Лист, с которым панель смонтирована: сменился вид - нужен новый экземпляр.
    RoofPanel: ({ params }: { params: { pageIndex: number } }) => {
      const [mounted] = useState(params.pageIndex);
      return <p>панель кровли листа {mounted}</p>;
    },
  };
});
// Мокрые помещения читают сервер; раздел проверяет WetPanel.test.tsx.
vi.mock('@/components/cad/wet/WetPanel', () => ({ WetPanel: () => <p>панель помещений</p> }));
// Отделка читает сервер; её раздел проверяет WorkspaceCadSideFinishes.test.tsx.
vi.mock('@/components/cad/finishes/CadFinishPanel', () => ({
  CadFinishPanel: () => <p>панель отделки</p>,
}));

import type { CadJobRead, CadMonolithSheetRead } from '@quantor/api-client';
import type { ReactNode } from 'react';

import type {
  IWorkspaceCadConstructions,
  IWorkspaceCadFacades,
  IWorkspaceCadMep,
  IWorkspaceCadMonolith,
  IWorkspaceCadSections,
  IWorkspaceCadSideProps,
  IWorkspaceCadZones,
} from './types';
import {
  WorkspaceCadSide,
  type IWorkspaceCadSideEdit,
  type IWorkspaceCadSideFacades,
  type IWorkspaceCadSideJobs,
  type IWorkspaceCadSidePipeline,
  type IWorkspaceCadSideSource,
  type IWorkspaceCadSideWet,
} from './WorkspaceCadSide';

const DETAIL = { job_id: 'j1', attempt: 2, result_attempt: 1 } as CadJobRead;

const JOB = {
  projectId: 'p1',
  revisionId: 'r1',
  jobId: 'j1',
  detail: DETAIL,
  failed: false,
  page: 0,
  view: 1,
  onSelectView: vi.fn(),
};

const onConvertCreated = vi.fn();
const CONVERT: NonNullable<IWorkspaceCadSideProps['convert']> = {
  projectId: 'p1',
  revisionId: 'r1',
  sheetId: 's0',
  pageIndex: 0,
  onCalibrate: vi.fn(),
  onJobCreated: onConvertCreated,
};

const VIEW: NonNullable<IWorkspaceCadSideProps['view']> = {
  diagnostics: diagnostics(),
  layers: {
    layers: ['WALLS'],
    visibleLayers: new Set([0]),
    onToggleLayer: vi.fn(),
    onSetLayersHidden: vi.fn(),
    pdfOpacity: 0.4,
    onPdfOpacityChange: vi.fn(),
    pdfOpacityActive: true,
    cadShown: true,
    previewAvailable: true,
    pointCount: 6,
    cropAvailable: false,
    cropVisible: false,
    onCropChange: vi.fn(),
  },
  remarks: {} as never,
};

const ZONES = {} as IWorkspaceCadZones;

const SECTIONS = (isSectionPage: boolean) =>
  ({
    status: 'ready',
    data: null,
    loadError: null,
    onReload: vi.fn(),
    pageIndex: 3,
    isSectionPage,
    starting: false,
    onStart: vi.fn(),
    deciding: false,
    onDecide: vi.fn(),
    actionError: null,
    activeLevelId: null,
    onSelectLevel: vi.fn(),
    markupVisible: true,
    onMarkupVisibleChange: vi.fn(),
    onOpenPage: vi.fn(),
  }) as IWorkspaceCadSections;

/** Режим «Правка» и тот же лист на проверке. */
const EDIT: IWorkspaceCadSideEdit = {
  editing: true,
  available: true,
  reader: false,
  viewing: false,
  formFor: null,
  linked: null,
  session: 0,
  drafts: null,
};
const REVIEW: IWorkspaceCadSideEdit = { ...EDIT, editing: false };

const mount = (
  patch: Partial<IWorkspaceCadSideProps> &
    IWorkspaceCadSideFacades &
    IWorkspaceCadSideJobs &
    IWorkspaceCadSidePipeline &
    IWorkspaceCadSideSource & { edit?: IWorkspaceCadSideEdit } = {},
) =>
  render(
    <WorkspaceCadSide
      state="ready"
      sheetLabel="1"
      loadError={null}
      onRetry={vi.fn()}
      job={JOB}
      convert={CONVERT}
      viewLoading={false}
      viewError={null}
      view={VIEW}
      {...patch}
    />,
  );

const FACADES = {
  status: 'ready',
  data: null,
  loadError: null,
  onReload: vi.fn(),
  starting: false,
  onStart: vi.fn(),
  deciding: false,
  onDecide: vi.fn(),
  actionError: null,
  activeViewId: null,
  onSelectView: vi.fn(),
  onPanelShown: vi.fn(),
  onOpenPage: vi.fn(),
} as IWorkspaceCadFacades;

const MEP = { parent: { jobId: 'j1' } } as IWorkspaceCadMep;

const CONSTRUCTIONS: IWorkspaceCadConstructions = {
  status: 'not-ready',
  data: null,
  notReadyText: 'Конструкции этого листа ещё не считались.',
  loadError: null,
  onReload: vi.fn(),
  calculating: false,
  actionError: null,
  onCompute: vi.fn(),
  levelsSaving: false,
  onSaveLevels: vi.fn(),
  activeGroup: null,
  onSelectGroup: vi.fn(),
};

const JOBS = (onSelectJob = vi.fn(), selectedJobId: string | null = 'j7') => ({
  projectId: 'p1',
  revisionId: 'r1',
  selectedJobId,
  onSelectJob,
});

const tabNames = () => screen.getAllByRole('tab').map((tab) => tab.textContent);
const openSheet = () => fireEvent.click(screen.getByRole('tab', { name: 'Лист' }));
/** Сворачиваемый блок раздела «Лист» по заголовку. */
const fold = (title: string) => {
  const details = screen.getByText(title).closest('details');
  if (details === null) throw new Error(`Блок «${title}» не сворачиваемый`);
  return details;
};

const MONOLITH_SHEET: CadMonolithSheetRead = {
  id: 'ms1',
  revision_id: 'r1',
  page_index: 1,
  title: 'План перекрытия на отм. +3.600',
  sheet_kind: 'horizontal',
  elevation_m: 3.6,
  building_keys: ['К1'],
  extraction_mode: 'vector',
  mask_status: 'ready',
  has_masks: true,
  counts: { slab: 1, slab_hole: 3 },
  areas_m2: { slab: 420.5 },
  qa_notes: [],
  updated_at: '2026-12-07T00:00:00Z',
};

const MONOLITH: IWorkspaceCadMonolith = {
  sheet: MONOLITH_SHEET,
  visible: true,
  onVisibleChange: vi.fn(),
  layers: {
    axes: true,
    plan_roi: true,
    vertical: true,
    vertical_review: true,
    stair_review: true,
    zone: false,
    capital: true,
    review: false,
    unresolved_zone: false,
    depth_label: false,
    slab: true,
    slab_hole: true,
    shaft_review: true,
    wall: true,
    column: true,
    beam: true,
    other: true,
  },
  onToggleLayer: vi.fn(),
  layerCounts: {
    axes: 0,
    plan_roi: 0,
    slab: 1,
    slab_hole: 3,
    shaft_review: 2,
    wall: 0,
    column: 0,
    beam: 0,
    other: 0,
    vertical: 0,
    vertical_review: 0,
    stair_review: 0,
    zone: 0,
    capital: 0,
    review: 0,
    unresolved_zone: 0,
    depth_label: 0,
  },
  masks: null,
  masksLoading: false,
  masksError: null,
  updating: false,
  updateError: null,
  onSetStatus: vi.fn(),
};

describe('WorkspaceCadSide', () => {
  it('вкладки «Отделка» и «Фасады» временно скрыты даже при переданных разделах', () => {
    mount({
      zones: ZONES,
      finishes: { projectId: 'p1', revisionId: null, pageIndex: null, load: true },
      facades: FACADES,
    });
    expect(screen.queryByRole('tab', { name: 'Отделка' })).toBeNull();
    expect(screen.queryByRole('tab', { name: 'Фасады' })).toBeNull();
  });

  it('без раздела фасадов вкладки «Фасады» нет', () => {
    mount();
    expect(screen.queryByRole('tab', { name: 'Фасады' })).toBeNull();
  });

  it('флаг `cad.facades_v2` и данные: «Фасады» перед «Замечаниями», смонтированы только открытыми', () => {
    mount({ facades: FACADES, facadesV2: true });
    expect(tabNames()).toEqual(['Слои', 'Фасады', 'Замечания', 'Лист']);
    // Закрытый раздел не смонтирован: иначе его разметка осталась бы на листе.
    expect(screen.getByRole('tab', { name: 'Слои' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.queryByText('панель фасадов')).toBeNull();
    fireEvent.click(screen.getByRole('tab', { name: 'Фасады' }));
    expect(screen.getByRole('tabpanel', { name: 'Фасады' })).toHaveTextContent('панель фасадов');
    fireEvent.click(screen.getByRole('tab', { name: 'Слои' }));
    expect(screen.queryByText('панель фасадов')).toBeNull();
  });

  it('«Фасады» доступны и без CAD листа, а открыт по умолчанию «Лист»', () => {
    mount({ state: 'none', job: null, view: null, facades: FACADES, facadesV2: true });
    expect(tabNames()).toEqual(['Фасады', 'Лист']);
    expect(screen.getByRole('tab', { name: 'Лист' })).toHaveAttribute('aria-selected', 'true');
  });

  it('«Фасады» - раздел проверки: в правке вкладки нет и раздел не смонтирован', () => {
    const facades = { facades: FACADES, facadesV2: true, sideTab: 'facades' };
    const { unmount } = mount({ ...facades, edit: REVIEW });
    expect(screen.getByText('панель фасадов')).toBeVisible();
    unmount();
    mount({ ...facades, zones: ZONES, edit: EDIT });
    expect(tabNames()).toEqual(['Зоны', 'Слои']);
    expect(screen.queryByText('панель фасадов')).toBeNull();
  });

  it('читатель: «Фасады» открываются без правки', () => {
    const reader = { ...REVIEW, available: false, reader: true, viewing: true };
    mount({ facades: FACADES, facadesV2: true, sideTab: 'facades', edit: reader });
    expect(screen.getByText('панель фасадов, без правки')).toBeVisible();
  });

  it.each([
    ['флаг включён, данных нет', { facadesV2: true }],
    ['флаг включён, раздел пуст', { facadesV2: true, facades: null }],
    ['флаг выключен, данные есть', { facadesV2: false, facades: FACADES }],
  ])('вкладки «Фасады» нет: %s', (_case, patch) => {
    // Раздел, запрошенный адресом, вкладку тоже не открывает.
    mount({ ...patch, sideTab: 'facades' });
    expect(tabNames()).toEqual(['Слои', 'Замечания', 'Лист']);
    expect(screen.queryByText('панель фасадов')).toBeNull();
  });

  it('лист плана: вкладки «Разрезы» нет', () => {
    mount({ sections: SECTIONS(false) });
    expect(screen.queryByRole('tab', { name: 'Разрезы' })).toBeNull();
  });

  it('страница-разрез: «Разрезы» первая и открыта по умолчанию', () => {
    mount({ sections: SECTIONS(true) });
    const tabs = screen.getAllByRole('tab');
    expect(tabs[0]).toHaveTextContent('Разрезы');
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tab', { name: 'Слои' })).toBeInTheDocument();
  });

  it('переход с плана на страницу-разрез открывает «Разрезы», хотя раздел выбирали', () => {
    const onSideTabChange = vi.fn();
    const props = {
      state: 'ready' as const,
      sheetLabel: '1',
      loadError: null,
      onRetry: vi.fn(),
      job: JOB,
      convert: CONVERT,
      viewLoading: false,
      viewError: null,
      view: VIEW,
      onSideTabChange,
    };
    const plan = { ...SECTIONS(false), pageIndex: 10 };
    const section = { ...SECTIONS(true), pageIndex: 3 };
    const { rerender } = render(<WorkspaceCadSide {...props} sections={plan} />);
    fireEvent.click(screen.getByRole('tab', { name: 'Замечания' }));
    rerender(<WorkspaceCadSide {...props} sections={section} />);
    expect(screen.getByRole('tab', { name: 'Разрезы' })).toHaveAttribute('aria-selected', 'true');
    expect(onSideTabChange).toHaveBeenLastCalledWith('sections');
  });

  it('страница-разрез: выбранная вручную вкладка не перебивается', () => {
    mount({ sections: SECTIONS(true), sideTab: 'remarks' });
    expect(screen.getByRole('tab', { name: 'Замечания' })).toHaveAttribute('aria-selected', 'true');
  });

  it('страница-разрез без вида: «Разрезы» открыты, «Лист» последний', () => {
    mount({ sections: SECTIONS(true), view: null, zones: ZONES });
    expect(tabNames()).toEqual(['Разрезы', 'Лист']);
    expect(screen.getByRole('tab', { name: 'Разрезы' })).toHaveAttribute('aria-selected', 'true');
  });

  it('лист с результатом: три раздела, открыт «Слои» с ползунком непрозрачности PDF', () => {
    mount();
    expect(tabNames()).toEqual(['Слои', 'Замечания', 'Лист']);
    expect(screen.getByRole('tab', { name: 'Слои' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText('Непрозрачность PDF')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'WALLS' })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Группа «Кладка и перегородки»' })).toBeChecked();
  });

  it('полный состав: проверка и правка показывают свои разделы, «Лист» последний', () => {
    const full = {
      sections: SECTIONS(true),
      zones: ZONES,
      constructions: CONSTRUCTIONS,
      finishes: { projectId: 'p1', revisionId: null, pageIndex: null, load: false },
      view: { ...VIEW, mep: MEP },
      facades: FACADES,
      style: {} as NonNullable<IWorkspaceCadSideProps['style']>,
      jobs: JOBS(),
    };
    const { unmount } = mount({ ...full, edit: REVIEW });
    expect(tabNames()).toEqual(['Разрезы', 'Слои', 'Конструкции', 'Замечания', 'Лист']);
    unmount();
    mount({ ...full, edit: EDIT });
    expect(tabNames()).toEqual(['Зоны', 'Трассы', 'Конструкции', 'Слои']);
    expect(screen.getByRole('tab', { name: 'Зоны' })).toHaveAttribute('aria-selected', 'true');
  });

  it('КР без DXF: проверка и просмотр не перекрывают друг друга, зоны - в правке', () => {
    const onSetStatus = vi.fn();
    const onToggleLayer = vi.fn();
    const sheet = {
      state: 'none' as const,
      job: null,
      view: null,
      zones: ZONES,
      monolith: {
        ...MONOLITH,
        sheet: {
          ...MONOLITH_SHEET,
          mask_status: 'needs_review' as const,
          qa_notes: ['Проверить оси'],
        },
        onSetStatus,
        onToggleLayer,
      },
    };
    const { unmount } = mount(sheet);
    expect(tabNames()).toEqual(['Проверка', 'Просмотр']);
    expect(screen.getByRole('tabpanel', { name: 'Проверка' })).toHaveTextContent('Проверить оси');
    expect(screen.getAllByText(/Проверить оси/)).toHaveLength(1);
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.queryByRole('checkbox', { name: 'Контуры' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'На проверку' })).toBeNull();
    // Принимают лист над чертежом: второй кнопки в панели нет.
    expect(screen.queryByRole('button', { name: /Принять/ })).toBeNull();
    expect(onSetStatus).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('tab', { name: 'Просмотр' }));
    expect(screen.getByRole('table', { name: 'Спецификация контуров' })).toBeVisible();
    expect(screen.queryByRole('button', { name: /Принять/ })).toBeNull();
    expect(screen.queryByText(/не запускалось/)).toBeNull();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Плиты (1)' }));
    expect(onToggleLayer).toHaveBeenCalledWith('slab');
    unmount();
    mount({ ...sheet, edit: EDIT });
    expect(tabNames()).toEqual(['Зоны']);
    expect(screen.getByText('панель зон')).toBeVisible();
    expect(screen.queryByRole('checkbox', { name: 'Контуры' })).toBeNull();
  });

  it('узкий экран: у того, кто может править, зоны видны в проверке, но без правки', () => {
    const narrow = { ...REVIEW, available: false, viewing: true };
    render(
      <WorkspaceCadSide
        {...({ state: 'none', job: null, view: null, zones: ZONES } as unknown as Parameters<
          typeof WorkspaceCadSide
        >[0])}
        edit={narrow}
      />,
    );
    expect(tabNames()).toContain('Зоны');
  });

  it('читатель: на листе КР нет вкладки «Зоны» и кнопок записи, на листе АР зоны есть', () => {
    const reader = { ...REVIEW, available: false, reader: true, viewing: true };
    const monolith = {
      ...MONOLITH,
      sheet: { ...MONOLITH_SHEET, mask_status: 'needs_review' as const },
      launch: { projectId: 'p1', revisionId: 'r1' },
      onRefineWithAi: vi.fn(),
    };
    const base = { state: 'none' as const, job: null, view: null, zones: ZONES, edit: reader };
    // Открытым разделом при заданном режиме владеет страница.
    for (const [sideTab, name] of [
      ['review', 'Проверка'],
      ['job', 'Просмотр'],
    ] as const) {
      const kr = mount({ ...base, monolith, sideTab });
      expect(tabNames()).toEqual(['Проверка', 'Просмотр']);
      expect(screen.getByRole('tabpanel', { name })).toHaveTextContent('без кнопки');
      expect(screen.queryByRole('button', { name: /Принять|Доработать|На проверку/ })).toBeNull();
      kr.unmount();
    }
    // Лист без масок: в «Просмотре» стоит та же панель проверки.
    const empty = { ...monolith.sheet, has_masks: false };
    const second = mount({ ...base, monolith: { ...monolith, sheet: empty } });
    expect(screen.getByText(/без кнопки/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Доработать/ })).toBeNull();
    second.unmount();
    mount(base);
    expect(tabNames()).toContain('Зоны');
  });

  it('версия и построение масок КР видны на листе один раз и без раскрытия блоков', () => {
    const volume = { projectId: 'p1', revisionId: 'r1' };
    const base = { state: 'none', job: null, view: null } as const;
    const monolith = {
      ...MONOLITH,
      launch: volume,
      masks: { generator_version: 'v0.19', elements: [] } as never,
      sheet: { ...MONOLITH_SHEET, mask_status: 'needs_review' },
    };
    const first = mount({ ...base, monolith });
    // Соседние вкладки остаются смонтированными, но видна только одна.
    const shown = (tab: string) =>
      within(screen.getByRole('tabpanel', { name: tab })).getAllByText(/запуск КР/);
    expect(shown('Проверка').map((item) => item.textContent)).toEqual(['запуск КР, лист v0.19']);
    fireEvent.click(screen.getByRole('tab', { name: 'Просмотр' }));
    expect(shown('Просмотр').map((item) => item.textContent)).toEqual(['запуск КР, лист v0.19']);
    first.unmount();

    // Оси есть, масок нет: блок слоёв и блок проверки стоят рядом.
    const empty = { ...monolith.sheet, has_masks: false, has_axes: true };
    const second = mount({ ...base, monolith: { ...monolith, sheet: empty } });
    expect(screen.getAllByText('запуск КР, версия тома')).toHaveLength(1);
    second.unmount();

    // Том КР ещё не обрабатывали: у листа нет записи, но кнопка есть.
    mount({ ...base, monolith: null, monolithVolume: volume });
    expect(screen.getByText('запуск КР, версия тома')).toBeVisible();
    expect(screen.getByText('Лист ещё не считали')).toBeVisible();
  });

  it('принятый лист открывает просмотр, проверка позволяет вернуть его в работу', () => {
    const onSetStatus = vi.fn();
    mount({
      monolith: {
        ...MONOLITH,
        sheet: { ...MONOLITH_SHEET, mask_status: 'approved' },
        onSetStatus,
      },
    });
    expect(screen.getByRole('tabpanel', { name: 'Просмотр' })).toBeVisible();
    expect(screen.getByText('панель файлов')).toBeVisible();
    fireEvent.click(screen.getByRole('tab', { name: 'Проверка' }));
    fireEvent.click(screen.getByRole('button', { name: 'Вернуть на проверку' }));
    expect(onSetStatus).toHaveBeenCalledWith('needs_review');
  });

  it('после ручного выбора проверки переход к просмотру ждёт подтверждения сервера', () => {
    const onSideTabChange = vi.fn();
    const panel = (monolith: IWorkspaceCadMonolith) => (
      <WorkspaceCadSide
        state="none"
        sheetLabel="А-2"
        loadError={null}
        onRetry={vi.fn()}
        job={null}
        convert={null}
        viewLoading={false}
        viewError={null}
        view={null}
        monolith={monolith}
        onSideTabChange={onSideTabChange}
      />
    );
    const { rerender } = render(panel(MONOLITH));
    fireEvent.click(screen.getByRole('tab', { name: 'Просмотр' }));
    fireEvent.click(screen.getByRole('tab', { name: 'Проверка' }));
    expect(screen.getByRole('tabpanel')).toHaveTextContent('Лист А-2');
    // Решение отправлено кнопкой над чертежом.
    rerender(panel({ ...MONOLITH, updateError: 'нет связи' }));
    expect(screen.getByRole('alert')).toHaveTextContent('нет связи');
    expect(onSideTabChange).toHaveBeenLastCalledWith('review');
    rerender(panel({ ...MONOLITH, sheet: { ...MONOLITH_SHEET, mask_status: 'approved' } }));
    expect(onSideTabChange).toHaveBeenLastCalledWith('job');
    expect(screen.getByRole('tabpanel', { name: 'Просмотр' })).toBeVisible();
  });

  it('один контур: прямой переход, вместо отдельной вкладки замечаний — рамка приёмки', () => {
    const cancelFrame = vi.fn();
    const onFocusMask = vi.fn();
    const onFitMask = vi.fn();
    mount({
      monolith: {
        ...MONOLITH,
        review: {
          href: '/queue',
          accepted: 0,
          total: 1,
          step: null,
          show: vi.fn(),
          accept: vi.fn(),
          drawing: true,
          draft: null,
          startFrame: vi.fn(),
          cancelFrame,
          drawFrame: vi.fn(),
          saveFrame: vi.fn(),
          locateFrame: vi.fn(),
        },
        onFocusMask,
        onFitMask,
        latestJob: {
          job_id: 'm1',
          revision_id: 'r1',
          stage_mode: 'auto_masks',
          status: 'succeeded',
          created_at: MONOLITH_SHEET.updated_at,
          finished_at: MONOLITH_SHEET.updated_at,
          page_indexes: null,
          error_code: null,
          error_message: null,
          attempt: 1,
        },
        masks: {
          revision_id: 'r1',
          page_index: 1,
          sheet_kind: 'horizontal',
          mask_status: 'ready',
          page_size_pt: [842, 595],
          rotation: 0,
          window_pt: null,
          elements: [
            { id: 'm-1', element_class: 'slab', polygons_pt: [], details: { outside: true } },
          ],
        },
      },
    });
    expect(screen.queryByRole('combobox')).toBeNull();
    expect(screen.getByText(/вне плиты/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Показать контур' }));
    expect(onFocusMask).toHaveBeenCalledWith('m-1');
    expect(onFitMask).toHaveBeenCalledWith('m-1');
    expect(screen.queryByRole('tab', { name: 'Замечания' })).toBeNull();
    expect(screen.getByText(/Обведите проблемное место/)).toBeVisible();
    fireEvent.click(screen.getByRole('tab', { name: 'Просмотр' }));
    expect(cancelFrame).toHaveBeenCalledOnce();
  });

  it('панель монолита показывает бейджи Масштаб/Оси и слои axes/plan_roi при ненулевых счётчиках', () => {
    mount({
      state: 'none',
      job: null,
      view: null,
      monolith: {
        ...MONOLITH,
        sheet: {
          ...MONOLITH_SHEET,
          has_masks: false,
          has_axes: true,
          scale_confirmed: true,
        },
        layerCounts: {
          ...MONOLITH.layerCounts,
          axes: 6,
          plan_roi: 1,
          slab: 0,
          slab_hole: 0,
          wall: 0,
          column: 0,
          beam: 0,
          other: 0,
        },
      },
    });
    expect(screen.getByRole('checkbox', { name: 'Контуры' })).toBeEnabled();
    expect(screen.getByText('Масштаб ✓')).toBeInTheDocument();
    expect(screen.getByText('Оси ✓')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Оси (6)' })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Область плана (1)' })).toBeChecked();
  });

  it('прежних вкладок «Масштаб», «Файлы», «Задание», «Задания», «Стояки», «Профиль оформления» нет', () => {
    mount({
      view: { ...VIEW, mep: MEP },
      style: {} as NonNullable<IWorkspaceCadSideProps['style']>,
      jobs: JOBS(),
    });
    ['Масштаб', 'Файлы', 'Задание', 'Задания', 'Стояки', 'Профиль оформления'].forEach((name) =>
      expect(screen.queryByRole('tab', { name })).toBeNull(),
    );
  });

  it('«Лист»: масштаб - человекочитаемая сводка без технических строк', () => {
    mount();
    openSheet();
    expect(screen.getByTestId('cad-scale-summary')).toBeVisible();
    expect(screen.getByTestId('cad-scale-summary')).toHaveTextContent('Масштаб 1:100');
    expect(screen.queryByText(/Независимые оси/)).toBeNull();
    expect(screen.queryByText(/Проверки движка/i)).toBeNull();
  });

  it('«Лист»: после масштаба результат попытки с результатом, затем файлы, затем ход', () => {
    mount();
    openSheet();
    const order = [
      screen.getByTestId('cad-scale-summary'),
      screen.getByText('результат попытки 1'),
      screen.getByText('панель файлов'),
      screen.getByText('ход задания j1'),
    ];
    order.slice(1).forEach((node, index) => {
      const before = order[index];
      expect(before).toBeDefined();
      expect(
        (before as HTMLElement).compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
    });
    expect(screen.getByText('результат попытки 1')).toBeVisible();
    expect(screen.getByText('панель файлов')).toBeVisible();
  });

  it('«Лист» без блока «Действия» и без запуска преобразования', () => {
    mount();
    openSheet();
    expect(screen.queryByText('Действия')).toBeNull();
    expect(screen.queryByText(/Запустить по выбранным/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Посчитать лист' })).toBeNull();
  });

  it('«Лист» с видом: ход свёрнут, инструменты документа не монтируются', () => {
    mount({ style: {} as NonNullable<IWorkspaceCadSideProps['style']>, jobs: JOBS() });
    openSheet();
    expect(fold('Ход расчёта')).not.toHaveAttribute('open');
    expect(fold('Ход расчёта')).toHaveTextContent('ход задания j1');
    expect(screen.queryByText('панель профиля')).toBeNull();
    expect(screen.queryByText(/список заданий/)).toBeNull();
  });

  it('«Трассы»: реестр стояков передан внутрь раздела', () => {
    mount({ view: { ...VIEW, mep: MEP }, edit: EDIT });
    expect(tabNames()).toEqual(['Трассы', 'Слои']);
    expect(screen.getByText('панель трасс')).toBeVisible();
    expect(screen.getByText('реестр стояков j1')).toBeInTheDocument();
  });

  it('задание листа упало: в «Листе» кнопки запуска нет, запуск - у бейджа в шапке', () => {
    mount({ view: null, job: { ...JOB, failed: true } });
    expect(tabNames()).toEqual(['Лист']);
    expect(screen.getByText('ход задания j1')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Посчитать лист' })).toBeNull();
  });

  it('вкладки «Обработка» нет, по умолчанию открыты «Слои»', () => {
    mount();
    expect(screen.queryByRole('tab', { name: 'Обработка' })).toBeNull();
    expect(screen.getByRole('tab', { name: 'Слои' })).toHaveAttribute('aria-selected', 'true');
  });

  it('раздел, открытый снаружи, главнее выбора по умолчанию и сообщает о смене', () => {
    const onSideTabChange = vi.fn();
    mount({ sideTab: 'remarks', onSideTabChange });
    expect(screen.getByRole('tab', { name: 'Замечания' })).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(screen.getByRole('tab', { name: 'Лист' }));
    expect(onSideTabChange).toHaveBeenCalledWith('job');
  });

  it('окно «Обработка» открывает «Трассы» и «Конструкции» по их id', () => {
    const { unmount } = mount({
      view: { ...VIEW, mep: MEP },
      zones: ZONES,
      sideTab: 'mep',
      edit: EDIT,
    });
    expect(screen.getByRole('tab', { name: 'Трассы' })).toHaveAttribute('aria-selected', 'true');
    unmount();
    mount({ constructions: CONSTRUCTIONS, sideTab: 'constructions' });
    expect(screen.getByRole('tab', { name: 'Конструкции' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });

  it('неизвестный раздел снаружи: у листа с видом открыты «Слои»', () => {
    mount({ sideTab: 'scale', zones: ZONES });
    expect(screen.getByRole('tab', { name: 'Слои' })).toHaveAttribute('aria-selected', 'true');
  });

  it('раздела нет у листа без вида: открыт «Лист», а не первая вкладка', () => {
    mount({ view: null, zones: ZONES, sideTab: 'mep' });
    expect(tabNames()).toEqual(['Лист']);
    expect(screen.getByRole('tab', { name: 'Лист' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText('ход задания j1')).toBeVisible();
  });

  it('«Лист»: блок «Ход расчёта» показывает ход выбранного задания для листа', () => {
    mount();
    openSheet();
    fireEvent.click(screen.getByText('Ход расчёта'));
    expect(fold('Ход расчёта')).toHaveTextContent('ход задания j1');
    expect(mocks.detail.mock.calls.at(-1)?.[0]).toMatchObject({ jobId: 'j1', selectedPage: 0 });
  });

  it('выбранный раздел остаётся при смене диагностики (переходе на другой лист)', () => {
    const view = mount();
    fireEvent.click(screen.getByRole('tab', { name: 'Замечания' }));
    view.rerender(
      <WorkspaceCadSide
        state="ready"
        sheetLabel="2"
        loadError={null}
        onRetry={vi.fn()}
        job={{ ...JOB, page: 1 }}
        convert={CONVERT}
        viewLoading={false}
        viewError={null}
        view={{ ...VIEW, diagnostics: diagnostics({ page_index: 1 }) }}
      />,
    );
    expect(screen.getByRole('tab', { name: 'Замечания' })).toHaveAttribute('aria-selected', 'true');
  });

  it('задание есть, вида нет (идёт или отказ): только «Лист», ход открыт', () => {
    mount({ view: null });
    expect(tabNames()).toEqual(['Лист']);
    expect(screen.getByText('ход задания j1')).toBeVisible();
    expect(screen.getByText('ход задания j1').closest('details')).toBeNull();
  });

  it('задание есть, вида нет: инструменты документа не загружаются под ходом', () => {
    mount({
      view: null,
      style: {} as NonNullable<IWorkspaceCadSideProps['style']>,
      jobs: JOBS(),
    });
    expect(screen.queryByText('Профиль оформления')).toBeNull();
    expect(screen.queryByText('Задания документа')).toBeNull();
  });

  it('вид читается: скелетон в разделе «Лист»', () => {
    mount({ view: null, viewLoading: true });
    expect(screen.getByRole('status', { name: 'Загрузка вида' })).toBeInTheDocument();
  });

  it('отказ чтения вида показан, задание остаётся доступным', () => {
    mount({ view: null, viewError: { code: 'CAD_JOB', text: 'не вышло' } });
    expect(screen.getByText('Результат расчёта не загружен')).toBeInTheDocument();
    expect(screen.getByText('ход задания j1')).toBeInTheDocument();
  });

  it('лист-источник без преобразования: вместо приглашения - данные с листа', () => {
    mount({ state: 'none', job: null, view: null, sourcePanel: <p>Панель листа</p> });
    expect(screen.queryByText('Лист ещё не считали')).toBeNull();
    expect(
      screen.getByText('Данные с листа уже в расчётах, преобразование в CAD ему не нужно.'),
    ).toBeInTheDocument();
    expect(screen.getByText('Панель листа')).toBeInTheDocument();
  });

  it('лист не преобразовывался: подсказка, панели с разделами нет, запуска здесь нет', () => {
    mount({ state: 'none', job: null, view: null });
    expect(screen.getByText('Лист ещё не считали')).toBeInTheDocument();
    expect(screen.queryByRole('tab')).toBeNull();
  });

  it('лист не преобразовывался: подсказка ведёт к кнопке над чертежом', () => {
    mount({ state: 'none', job: null, view: null });
    expect(screen.getByText(/кнопка «Посчитать лист» над чертежом/)).toBeInTheDocument();
  });

  it('лист не выбран', () => {
    mount({ state: 'no-sheet', job: null, view: null });
    expect(screen.getByText('Лист не выбран.')).toBeInTheDocument();
  });

  it('загрузка заданий и отказ с повтором', () => {
    const { unmount } = mount({ state: 'loading', job: null, view: null });
    expect(screen.getByRole('status', { name: 'Загрузка заданий листа' })).toBeInTheDocument();
    unmount();

    const onRetry = vi.fn();
    mount({ state: 'error', job: null, view: null, loadError: 'нет связи', onRetry });
    expect(screen.getByRole('alert')).toHaveTextContent('нет связи');
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('с разделом зон: в проверке вкладки нет, в правке она первая и открыта', () => {
    const { unmount } = mount({ zones: ZONES, edit: REVIEW });
    expect(tabNames()).toEqual(['Слои', 'Замечания', 'Лист']);
    expect(screen.getByText('панель зон')).not.toBeVisible();
    unmount();
    mount({ zones: ZONES, edit: EDIT });
    expect(tabNames()).toEqual(['Зоны', 'Слои']);
    expect(screen.getByText('панель зон')).toBeVisible();
  });

  it('лист без задания: открыт «Лист» с подсказкой о преобразовании, зоны - в правке', () => {
    const sheet = { state: 'none' as const, job: null, view: null, zones: ZONES };
    const { unmount } = mount({ ...sheet, edit: REVIEW });
    expect(tabNames()).toEqual(['Лист']);
    expect(screen.getByRole('tab', { name: 'Лист' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText('Лист ещё не считали')).toBeVisible();
    unmount();
    mount({ ...sheet, edit: EDIT });
    expect(tabNames()).toEqual(['Зоны']);
    expect(screen.getByText('панель зон')).toBeVisible();
  });

  it('раздел «Конструкции» стоит после «Слоёв»; запуск расчёта - только в правке', () => {
    const { unmount } = mount({ constructions: CONSTRUCTIONS });
    expect(tabNames()).toEqual(['Слои', 'Конструкции', 'Замечания', 'Лист']);
    fireEvent.click(screen.getByRole('tab', { name: 'Конструкции' }));
    expect(screen.queryByRole('button', { name: 'Посчитать конструкции' })).toBeNull();
    unmount();
    mount({ constructions: CONSTRUCTIONS, edit: EDIT });
    expect(screen.getByRole('button', { name: 'Посчитать конструкции' })).toBeVisible();
  });

  it('история из окна обработки открывает задание и возвращает к листу', () => {
    const onSelectJob = vi.fn();
    const onSideTabChange = vi.fn();
    mount({ jobs: JOBS(onSelectJob), sideTab: 'jobs', onSideTabChange });
    expect(screen.getByRole('tabpanel', { name: 'Задания документа' })).toBeVisible();
    fireEvent.click(screen.getByText('список заданий, выбрано j7'));
    expect(onSelectJob).toHaveBeenCalledWith('j9');
    expect(onSideTabChange).toHaveBeenCalledWith('job');
  });

  it('лист без задания: из окна обработки доступен профиль, история не монтируется', () => {
    mount({
      state: 'none',
      job: null,
      view: null,
      sideTab: 'style',
      style: {} as NonNullable<IWorkspaceCadSideProps['style']>,
      jobs: JOBS(vi.fn(), null),
    });
    expect(tabNames()).toEqual(['Профиль оформления', 'Лист']);
    expect(screen.getByText('панель профиля')).toBeVisible();
    expect(screen.queryByText(/список заданий/)).toBeNull();
  });

  it('без jobs и style блоков «Задания документа» и «Профиль оформления» нет', () => {
    mount();
    expect(screen.queryByText('Задания документа')).toBeNull();
    expect(screen.queryByText('Профиль оформления')).toBeNull();
  });
});

describe('раздел «Кровля»', () => {
  const tabs = () => screen.getAllByRole('tab').map((tab) => tab.textContent);
  const props: IWorkspaceCadSideProps = {
    state: 'ready',
    sheetLabel: '1',
    loadError: null,
    onRetry: vi.fn(),
    job: JOB,
    convert: CONVERT,
    viewLoading: false,
    viewError: null,
    view: VIEW,
    constructions: {
      status: 'loading',
      data: null,
      notReadyText: null,
      loadError: null,
      onReload: vi.fn(),
      calculating: false,
      actionError: null,
      onCompute: vi.fn(),
      levelsSaving: false,
      onSaveLevels: vi.fn(),
      activeGroup: null,
      onSelectGroup: vi.fn(),
    },
  };
  const roofOf = (pageIndex: number) =>
    ({ params: { revisionId: 'r1', jobId: 'j1', pageIndex, view: 1 } }) as NonNullable<
      IWorkspaceCadSideProps['roof']
    >;
  const roof = roofOf(0);

  it('есть только у листа кровли и стоит сразу после «Конструкций»', () => {
    const { rerender } = render(<WorkspaceCadSide {...props} roof={null} />);
    expect(tabs()).not.toContain('Кровля');
    rerender(<WorkspaceCadSide {...props} roof={roof} />);
    const names = tabs();
    expect(names[names.indexOf('Конструкции') + 1]).toBe('Кровля');
  });

  it('«Мокрые помещения» стоят после «Кровли» и есть, только когда они у листа есть', () => {
    const wet = { params: roof.params } as NonNullable<IWorkspaceCadSideWet['wet']>;
    const { rerender } = render(<WorkspaceCadSide {...props} roof={roof} />);
    expect(tabs()).not.toContain('Мокрые помещения');
    rerender(<WorkspaceCadSide {...props} roof={roof} wet={wet} />);
    const names = tabs();
    expect(names[names.indexOf('Кровля') + 1]).toBe('Мокрые помещения');
  });

  it('у другого листа свой экземпляр раздела: ошибка и подтверждение не переносятся', () => {
    const { rerender } = render(<WorkspaceCadSide {...props} roof={roof} />);
    expect(screen.getByText('панель кровли листа 0')).toBeInTheDocument();
    rerender(<WorkspaceCadSide {...props} roof={roofOf(1)} />);
    expect(screen.getByText('панель кровли листа 1')).toBeInTheDocument();
  });

  it('без показанного вида раздела нет', () => {
    render(<WorkspaceCadSide {...props} view={null} roof={roof} />);
    expect(screen.queryByRole('tab', { name: 'Кровля' })).toBeNull();
  });
});

describe('выбранная конструкция в панели', () => {
  const card = {
    construction: construction({ id: 'wall' }),
    place: [10, 20, 30, 40] as const,
    doors: 0,
    groupCount: 1,
    saving: false,
    error: null,
    onClose: vi.fn(),
    onSave: vi.fn(),
    onBulk: vi.fn(),
    onAccept: vi.fn(),
  };

  it('форма есть только в правке: без неё конструкцию показывает карточка над чертежом', () => {
    const { unmount } = mount({ constructionCard: card, edit: REVIEW });
    expect(screen.queryByTestId('construction-card')).toBeNull();
    unmount();
    mount({ constructionCard: card, edit: EDIT });
    expect(screen.getByTestId('construction-card')).toBeInTheDocument();
  });
});
