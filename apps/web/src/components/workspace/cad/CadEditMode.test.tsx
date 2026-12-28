import type { CadConstructionRead } from '@quantor/api-client';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState, type FC, type ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { diagnostics } from '@/components/cad/viewer/fixtures';
import { zoneFixture } from '@/components/cad/viewer/zoneModeTestUtils';
import { construction, constructionsRead } from '@/lib/cad/constructions-fixtures';
import type { BboxPt } from '@/lib/cad/remarks';
import { useWorkspaceStore } from '@/store/workspace';

const mocks = vi.hoisted(() => ({
  permissions: ['document.upload'] as string[],
  planMounts: 0,
  query: '',
}));
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(mocks.query),
}));
vi.mock('@/lib/session', () => ({
  useHasPermission: (name: string) => mocks.permissions.includes(name),
}));
vi.mock('@/components/cad/viewer/CadZonesPanel', () => ({
  CadZonesPanel: ({ autoZones, canEdit = true }: { autoZones?: unknown; canEdit?: boolean }) => (
    <p>
      панель зон{autoZones ? <button type="button">Разметить автоматически</button> : null}
      {canEdit && <button type="button">Отрисовать зону</button>}
    </p>
  ),
}));
vi.mock('@/components/cad/viewer/CadZonesQuality', () => ({
  CadZonesQuality: ({ canEdit = true }: { canEdit?: boolean }) =>
    canEdit ? <button type="button">Удалить все зоны</button> : <p>сверка зон</p>,
}));
vi.mock('@/components/cad/viewer/CadRemarksPanel', () => ({
  CadRemarksPanel: () => <input aria-label="Черновик замечания" />,
}));
vi.mock('@/components/cad/mep/CadMepPanel', () => ({
  CadMepPanel: ({ risers, canEdit = true }: { risers?: ReactNode; canEdit?: boolean }) => (
    <div>
      {canEdit && <button type="button">Принять вид</button>}
      {risers}
    </div>
  ),
}));
vi.mock('@/components/cad/risers/CadRisersPanel', () => ({ CadRisersPanel: () => null }));
vi.mock('./CadStylePanel', () => ({ CadStylePanel: () => <p>панель профиля</p> }));
vi.mock('@/components/cad/CadJobDetail', () => ({ CadJobDetail: () => <p>ход</p> }));
vi.mock('@/components/cad/CadResult', () => ({ CadResult: () => <p>результат</p> }));
vi.mock('@/components/cad/viewer/CadFilesSection', () => ({ CadFilesSection: () => null }));

import type {
  IWorkspaceCadConstructions,
  IWorkspaceCadMep,
  IWorkspaceCadMonolith,
  IWorkspaceCadSections,
  IWorkspaceCadSideProps,
  IWorkspaceCadView,
  IWorkspaceCadZones,
} from './types';
import type { IWorkspaceCadZonesState } from './useWorkspaceCadZones';
import { useCadEditControls, useCadSideMode } from './useCadEditMode';
import { EditModeToggle } from './EditModeToggle';
import { WorkspaceCadSide } from './WorkspaceCadSide';

const VIEW: IWorkspaceCadView = {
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
  mep: { parent: { jobId: 'j1' } } as IWorkspaceCadMep,
  remarks: { marking: false } as IWorkspaceCadView['remarks'],
};
const zones = (patch: Partial<IWorkspaceCadZones> = {}) =>
  ({ drawing: false, shapeEdit: null, saving: false, zones: [], ...patch }) as IWorkspaceCadZones;
const CONSTRUCTIONS: IWorkspaceCadConstructions = {
  status: 'ready',
  data: constructionsRead(),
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
  rebuild: { count: 1, pending: false, onRebuild: vi.fn() },
  reconvert: { count: 1, pending: false, queued: false, onReconvert: vi.fn() },
};
const SHEET: IWorkspaceCadSideProps = {
  state: 'ready',
  sheetLabel: '1',
  loadError: null,
  onRetry: vi.fn(),
  job: {
    projectId: 'p1',
    revisionId: 'r1',
    jobId: 'j1',
    detail: null,
    failed: false,
    page: 0,
    view: 1,
    onSelectView: vi.fn(),
  },
  convert: null,
  viewLoading: false,
  viewError: null,
  view: VIEW,
  zones: zones(),
  constructions: CONSTRUCTIONS,
};
const PLACE: BboxPt = [10, 20, 30, 40];

const Plan: FC = () => {
  useState(() => (mocks.planMounts += 1));
  return <p>план</p>;
};

interface IHarnessProps {
  readonly sideParam?: string | null;
  readonly sheet?: Partial<IWorkspaceCadSideProps>;
  /** Выбранная конструкция: выбором владеет страница, а не режим. */
  readonly chosen?: CadConstructionRead | null;
  /** Решение по листу отправлено и ждёт ответа. */
  readonly approving?: boolean;
  readonly onLeave?: () => void;
}

/** Страница листа в миниатюре: настоящие хуки режима, кнопка полосы и правая панель. */
const Harness: FC<IHarnessProps> = ({
  sideParam = null,
  sheet = {},
  chosen: initial = null,
  approving = false,
  onLeave,
}) => {
  const mode = useCadSideMode(sideParam);
  const [chosen, setChosen] = useState(initial);
  const side: IWorkspaceCadSideProps = {
    ...SHEET,
    ...sheet,
    constructionCard: chosen && {
      construction: chosen,
      place: PLACE,
      doors: 0,
      groupCount: 1,
      saving: false,
      error: null,
      onClose: () => setChosen(null),
      onSave: vi.fn(),
      onBulk: vi.fn(),
      onAccept: vi.fn(),
    },
  };
  const controls = useCadEditControls({
    mode,
    side,
    shown: true,
    approvalPending: approving,
    onLeave,
  });
  return (
    <>
      <button type="button" onClick={() => controls.openPanel('mep')}>
        окно: трассы
      </button>
      <button type="button" onClick={() => controls.openPanel('style')}>
        окно: профиль
      </button>
      <button type="button" onClick={() => controls.openEdit('constructions', chosen?.id ?? null)}>
        карточка: исправить
      </button>
      {controls.toggle && <EditModeToggle {...controls.toggle} />}
      <Plan />
      <WorkspaceCadSide
        {...side}
        sideTab={controls.sideTab}
        onSideTabChange={controls.onSideTabChange}
        edit={controls.side}
      />
    </>
  );
};

const button = (name: string | RegExp) => screen.getByRole('button', { name });
const noButton = (name: string | RegExp) => screen.queryByRole('button', { name });
const tabs = () => screen.getAllByRole('tab').map((tab) => tab.textContent);
const openTabName = () =>
  screen.getAllByRole('tab').find((tab) => tab.getAttribute('aria-selected') === 'true')
    ?.textContent;
const REVIEW_TABS = ['Итог', 'Слои', 'Конструкции', 'Замечания', 'Лист'];
const EDIT_TABS = ['Зоны', 'Трассы', 'Конструкции', 'Слои'];

describe('режим «Правка» листа CAD', () => {
  beforeEach(() => {
    mocks.permissions = ['document.upload'];
    mocks.planMounts = 0;
    mocks.query = '';
    useWorkspaceStore.setState({ rightCollapsed: false, tool: 'pointer' });
  });

  it('новый заход - проверка; «Исправить» и «Готово» - одна кнопка, раздел помнится за режимом', () => {
    render(<Harness />);
    expect(tabs()).toEqual(REVIEW_TABS);
    expect(openTabName()).toBe('Итог');
    fireEvent.click(screen.getByRole('tab', { name: 'Замечания' }));
    const toggle = button('Исправить');
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    toggle.focus();
    fireEvent.click(toggle);
    expect(button('Готово')).toBe(toggle);
    expect(toggle).toHaveAttribute('aria-pressed', 'true');
    expect(toggle).toHaveFocus();
    expect(tabs()).toEqual(EDIT_TABS);
    expect(openTabName()).toBe('Зоны');
    fireEvent.click(screen.getByRole('tab', { name: 'Трассы' }));
    fireEvent.click(button('Готово'));
    expect(openTabName()).toBe('Замечания');
    fireEvent.click(button('Исправить'));
    expect(openTabName()).toBe('Трассы');
  });

  it.each([
    ['zones', 'Зоны'],
    ['mep', 'Трассы'],
  ])('ссылка ?side=%s открывает лист сразу в правке', (side, name) => {
    const onLeave = vi.fn();
    render(<Harness sideParam={side} onLeave={onLeave} />);
    expect(button('Готово')).toBeInTheDocument();
    expect(openTabName()).toBe(name);
    fireEvent.click(button('Готово'));
    expect(onLeave).toHaveBeenCalledTimes(1);
    expect(tabs()).toEqual(REVIEW_TABS);
  });

  describe('ссылка на группу: ?side=zones&group=', () => {
    const LINKED_TABS = ['Итог', 'Слои', 'Зоны', 'Конструкции', 'Замечания', 'Лист'];
    const autoZones = {} as IWorkspaceCadZones['autoZones'];
    const link = (page = 1) => `revision=r1&page=${page}&side=zones&group=finish%7Cwall`;
    beforeEach(() => {
      mocks.query = link();
    });

    it('проверка с разделом «Зоны» только для чтения; «Исправить» ведёт в правку на «Зоны»', () => {
      render(<Harness sideParam="zones" sheet={{ zones: zones({ autoZones }) }} />);
      expect(tabs()).toEqual(LINKED_TABS);
      expect(openTabName()).toBe('Зоны');
      expect(screen.getByText('панель зон')).toBeVisible();
      expect(noButton('Отрисовать зону')).toBeNull();
      expect(noButton('Разметить автоматически')).toBeNull();
      fireEvent.click(button('Исправить'));
      expect(tabs()).toEqual(EDIT_TABS);
      expect(openTabName()).toBe('Зоны');
      expect(button('Отрисовать зону')).toBeInTheDocument();
      expect(button('Разметить автоматически')).toBeInTheDocument();
      fireEvent.click(button('Готово'));
      expect(tabs()).toEqual(REVIEW_TABS);
      expect(openTabName()).toBe('Итог');
    });

    it('ушли с раздела - состав обычный; щелчок по нему самому ничего не меняет', () => {
      render(<Harness sideParam="zones" />);
      fireEvent.click(screen.getByRole('tab', { name: 'Зоны' }));
      expect(tabs()).toEqual(LINKED_TABS);
      fireEvent.click(screen.getByRole('tab', { name: 'Слои' }));
      expect(tabs()).toEqual(REVIEW_TABS);
      expect(openTabName()).toBe('Слои');
    });

    it('ушли с листа - состав обычный, хотя ссылка осталась в адресе', () => {
      const { rerender } = render(<Harness sideParam="zones" />);
      mocks.query = `${link()}&screen=cad`;
      rerender(<Harness sideParam="zones" />);
      expect(tabs()).toEqual(LINKED_TABS);
      mocks.query = link(2);
      rerender(<Harness sideParam="zones" />);
      expect(tabs()).toEqual(REVIEW_TABS);
      expect(openTabName()).toBe('Итог');
      expect(button('Исправить')).toBeInTheDocument();
    });

    it('роль без права видит свой обычный состав с открытыми «Зонами»', () => {
      mocks.permissions = [];
      render(<Harness sideParam="zones" />);
      expect(openTabName()).toBe('Зоны');
      expect(tabs()).toContain('Трассы');
      fireEvent.click(screen.getByRole('tab', { name: 'Слои' }));
      expect(tabs()).toContain('Зоны');
    });
  });

  it('ссылка ?side=remarks остаётся проверкой; новая ссылка на открытом листе действует', () => {
    const { rerender } = render(<Harness sideParam="remarks" />);
    expect(openTabName()).toBe('Замечания');
    rerender(<Harness sideParam="zones" />);
    expect(openTabName()).toBe('Зоны');
    rerender(<Harness sideParam={null} />);
    expect(openTabName()).toBe('Зоны');
  });

  it('переключение не монтирует план заново и не теряет черновик замечания', () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole('tab', { name: 'Замечания' }));
    fireEvent.change(screen.getByLabelText('Черновик замечания'), { target: { value: 'щель' } });
    fireEvent.click(button('Исправить'));
    expect(screen.getByLabelText('Черновик замечания')).not.toBeVisible();
    fireEvent.click(button('Готово'));
    expect(screen.getByLabelText('Черновик замечания')).toHaveValue('щель');
    expect(mocks.planMounts).toBe(1);
  });

  it('свёрнутая правая панель раскрывается: инструменты правки в ней', () => {
    useWorkspaceStore.setState({ rightCollapsed: true });
    render(<Harness />);
    fireEvent.click(button('Исправить'));
    expect(useWorkspaceStore.getState().rightCollapsed).toBe(false);
  });

  it('конструкции не посчитаны: «Итога» нет, проверка открывается на «Слоях»', () => {
    render(<Harness sheet={{ constructions: { ...CONSTRUCTIONS, data: null } }} />);
    expect(screen.queryByRole('tab', { name: 'Итог' })).toBeNull();
    expect(openTabName()).toBe('Слои');
  });

  describe('карточка конструкции', () => {
    const wall = construction({ id: 'a' });

    it('«Исправить» с карточки: конструкция выбрана, форма открыта, фокус в ней', () => {
      render(<Harness chosen={wall} />);
      expect(screen.queryByTestId('construction-card')).toBeNull();
      fireEvent.click(button('карточка: исправить'));
      expect(button('Готово')).toBeInTheDocument();
      expect(openTabName()).toBe('Конструкции');
      expect(screen.getByTestId('construction-card')).toBeVisible();
      expect(button('Принять')).toBeEnabled();
      expect(screen.getByText('Параметры').closest('details')).toHaveAttribute('open');
      expect(screen.getByLabelText('Материал')).toHaveFocus();
    });

    it('в правку пришли кнопкой полосы - форма свёрнута', () => {
      render(<Harness chosen={wall} />);
      fireEvent.click(button('Исправить'));
      expect(screen.getByText('Параметры').closest('details')).not.toHaveAttribute('open');
    });

    it('несохранённые параметры: «Готово» спрашивает, «Остаться» хранит, «Не сохранять» сбрасывает', () => {
      render(<Harness chosen={wall} />);
      fireEvent.click(button('карточка: исправить'));
      const material = () => screen.getByLabelText('Материал');
      fireEvent.change(material(), { target: { value: 'aerated_concrete' } });
      fireEvent.click(button('Готово'));
      expect(screen.getByRole('dialog')).toHaveTextContent('параметры конструкции');
      fireEvent.click(button('Остаться в правке'));
      expect(material()).toHaveValue('aerated_concrete');
      expect(button('Готово')).toBeInTheDocument();

      fireEvent.click(button('Готово'));
      fireEvent.click(button('Не сохранять'));
      expect(button('Исправить')).toBeInTheDocument();
      expect(screen.queryByTestId('construction-card')).toBeNull();
      fireEvent.click(button('карточка: исправить'));
      expect(material()).toHaveValue('');
      fireEvent.click(button('Готово'));
      expect(button('Исправить')).toBeInTheDocument();
    });
  });

  it('высоты листа и запуски - только в правке; несохранённая высота не теряется молча', () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole('tab', { name: 'Конструкции' }));
    expect(screen.getByText(/Высота этажа:/)).toBeVisible();
    expect(noButton('Сохранить высоты')).toBeNull();
    expect(noButton('Пересчитать')).toBeNull();
    expect(noButton(/Перестроить по замечаниям/)).toBeNull();
    expect(noButton(/Повторить PDF→DXF/)).toBeNull();
    fireEvent.click(button('Исправить'));
    fireEvent.click(screen.getByRole('tab', { name: 'Конструкции' }));
    expect(button('Пересчитать')).toBeEnabled();
    expect(button('Перестроить по замечаниям (1)')).toBeEnabled();
    expect(button('Повторить PDF→DXF по замечаниям (1)')).toBeEnabled();
    fireEvent.change(screen.getByLabelText('Высота этажа, мм', { selector: 'input' }), {
      target: { value: '3200' },
    });
    fireEvent.click(button('Готово'));
    expect(screen.getByRole('dialog')).toHaveTextContent('высоты листа');
  });

  it.each([
    [{ drawing: true }, 'закончите рисование зоны'],
    [{ shapeEdit: { id: 'z', mode: 'edit' as const } }, 'правку контура'],
    [{ shapeEdit: { id: 'z', mode: 'split' as const } }, 'разрез зоны'],
    [{ saving: true }, 'Дождитесь сохранения'],
  ])('контур не закончен %o: «Готово» закрыто и сказано почему', (patch, text) => {
    const { rerender } = render(<Harness sideParam="zones" sheet={{ zones: zones(patch) }} />);
    expect(button('Готово')).toBeDisabled();
    expect(button('Готово')).toHaveAccessibleDescription(expect.stringContaining(text));
    // Окно «Обработка листа» незаконченный контур тоже не обрывает.
    fireEvent.click(button('окно: профиль'));
    expect(tabs()).toEqual(EDIT_TABS);
    rerender(<Harness sideParam="zones" />);
    fireEvent.click(button('Готово'));
    expect(tabs()).toEqual(REVIEW_TABS);
  });

  it('окно «Обработка листа»: «Трассы» включают правку, инструмент документа - проверку', () => {
    render(<Harness sheet={{ style: {} as NonNullable<IWorkspaceCadSideProps['style']> }} />);
    fireEvent.click(button('окно: трассы'));
    expect(openTabName()).toBe('Трассы');
    expect(button('Готово')).toBeInTheDocument();
    fireEvent.click(button('окно: профиль'));
    expect(openTabName()).toBe('Профиль оформления');
    expect(button('Исправить')).toBeInTheDocument();
  });

  it('виды принимают только в правке, в «Трассах»', () => {
    render(<Harness />);
    expect(noButton('Принять вид')).toBeNull();
    fireEvent.click(button('Исправить'));
    fireEvent.click(screen.getByRole('tab', { name: 'Трассы' }));
    expect(button('Принять вид')).toBeVisible();
  });

  it('решение отправлено или участок отмечают: в правку пока нельзя', () => {
    const { rerender } = render(<Harness approving />);
    expect(button('Исправить')).toBeDisabled();
    expect(button('Исправить')).toHaveAccessibleDescription(
      expect.stringContaining('Дождитесь ответа по приёмке листа.'),
    );
    rerender(
      <Harness
        sheet={{
          view: { ...VIEW, remarks: { marking: true } as IWorkspaceCadView['remarks'] },
        }}
      />,
    );
    expect(button('Исправить')).toHaveAccessibleDescription(
      expect.stringContaining('отметку участка'),
    );
  });

  it('маски КР: переход в правку отменяет начатую рамку и возвращает скрытую маску', () => {
    const cancelFrame = vi.fn();
    const onVisibleChange = vi.fn();
    const monolith = {
      sheet: { has_masks: false },
      visible: false,
      onVisibleChange,
      review: { drawing: true, draft: null, step: 1, cancelFrame },
    } as unknown as IWorkspaceCadMonolith;
    const Probe = () => {
      const mode = useCadSideMode(null);
      const controls = useCadEditControls({
        mode,
        side: { ...SHEET, monolith },
        shown: true,
        approvalPending: false,
      });
      return (
        <button type="button" onClick={controls.toggle?.onToggle}>
          {controls.editing ? 'правка' : 'проверка'}
        </button>
      );
    };
    render(<Probe />);
    fireEvent.click(button('проверка'));
    expect(button('правка')).toBeInTheDocument();
    expect(cancelFrame).toHaveBeenCalledTimes(1);
    expect(onVisibleChange).toHaveBeenCalledWith(true);
  });

  it('листа без правки: кнопки нет, но режим переживает такой лист', () => {
    const section: Partial<IWorkspaceCadSideProps> = {
      state: 'none',
      job: null,
      view: null,
      sections: { isSectionPage: true, status: 'loading', data: null } as IWorkspaceCadSections,
    };
    const { rerender } = render(<Harness sideParam="mep" />);
    rerender(<Harness sideParam="mep" sheet={section} />);
    expect(noButton('Исправить')).toBeNull();
    expect(noButton('Готово')).toBeNull();
    expect(tabs()).toEqual(['Разрезы', 'Лист']);
    rerender(<Harness sideParam="mep" />);
    expect(button('Готово')).toBeInTheDocument();
    expect(openTabName()).toBe('Трассы');
  });

  it('роль без права на правку: режима нет, зоны и трассы смотрят в проверке', async () => {
    mocks.permissions = [];
    const { rerender } = render(<Harness sideParam="zones" chosen={construction({ id: 'a' })} />);
    expect(noButton('Исправить')).toBeNull();
    expect(noButton('Готово')).toBeNull();
    fireEvent.click(button('карточка: исправить'));
    expect(screen.queryByTestId('construction-card')).toBeNull();
    expect(new Set(tabs())).toEqual(new Set([...REVIEW_TABS, 'Зоны', 'Трассы']));
    expect(openTabName()).toBe('Зоны');
    fireEvent.click(button('окно: трассы'));
    expect(openTabName()).toBe('Трассы');
    fireEvent.click(screen.getByRole('tab', { name: 'Слои' }));
    expect(openTabName()).toBe('Слои');
    fireEvent.click(screen.getByRole('tab', { name: 'Зоны' }));
    expect(openTabName()).toBe('Зоны');
    // Сеанс дочитан: право есть - ссылка срабатывает.
    mocks.permissions = ['document.upload'];
    act(() => rerender(<Harness sideParam="zones" chosen={construction({ id: 'a' })} />));
    await waitFor(() => expect(openTabName()).toBe('Зоны'));
  });

  it('«Разметить автоматически» зоны - только с правом на правку', () => {
    const sheet = {
      zones: zones({ autoZones: { onStart: vi.fn(), starting: false, error: null } }),
    };
    const { unmount } = render(<Harness sideParam="zones" sheet={sheet} />);
    expect(button('Разметить автоматически')).toBeInTheDocument();
    unmount();
    mocks.permissions = [];
    render(<Harness sideParam="zones" sheet={sheet} />);
    expect(screen.getByText('панель зон')).toBeInTheDocument();
    expect(noButton('Разметить автоматически')).toBeNull();
  });

  it('действия в «Зонах» - только с правом на правку', () => {
    const sheet = {
      zones: {
        ...zones({ zones: [zoneFixture({ id: 'z1' })] }),
        tools: { scope: 's' } as IWorkspaceCadZonesState['zones']['tools'],
      },
      finishes: {
        projectId: 'p1',
        revisionId: 'r1',
        pageIndex: 0,
        load: true,
      } as IWorkspaceCadSideProps['finishes'],
    };
    const names = ['Отрисовать зону', 'Удалить все зоны', 'Выбрать контур'];
    const { unmount } = render(<Harness sideParam="zones" sheet={sheet} />);
    for (const name of names) expect(button(name)).toBeInTheDocument();
    unmount();
    mocks.permissions = [];
    render(<Harness sideParam="zones" sheet={sheet} />);
    expect(screen.getByText('сверка зон')).toBeInTheDocument();
    for (const name of names) expect(noButton(name)).toBeNull();
  });

  it('роль без права: формы конструкции нет, одобрения в «Трассах» тоже', () => {
    mocks.permissions = [];
    render(<Harness chosen={construction({ id: 'a' })} />);
    expect(screen.queryByTestId('construction-card')).toBeNull();
    fireEvent.click(screen.getByRole('tab', { name: 'Трассы' }));
    expect(noButton('Принять вид')).toBeNull();
  });

  it('причина блокировки - строкой над полосой: кнопку «Готово» она не двигает', () => {
    render(<Harness sideParam="zones" sheet={{ zones: zones({ drawing: true }) }} />);
    const hint = screen.getByRole('note');
    expect(hint).toHaveTextContent(
      'Сначала закончите рисование зоны: „Закончить рисование“ или Esc.',
    );
    expect(hint).toHaveClass('absolute');
  });
});
