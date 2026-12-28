import type { CadMonolithSheetRead } from '@quantor/api-client';
import { fireEvent, render, screen } from '@testing-library/react';
import { useState, type ComponentProps, type FC } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ConstructionCard } from '@/components/workspace/cad/ConstructionCard';
import type { IWorkspaceCad } from '@/components/workspace/cad/useWorkspaceCad';
import { useCadLayerVisibility } from '@/components/workspace/cad/useCadLayerVisibility';
import { construction, constructionsRead, opening } from '@/lib/cad/constructions-fixtures';
import { DEFAULT_MONOLITH_VISIBLE_LAYERS } from '@/lib/cad/monolith-painter';
import { writeStoredNumber } from '@/lib/cad/useStoredNumber';
import { SHEET_STATUS } from '@/lib/sheet-status';
import { useWorkspaceStore } from '@/store/workspace';

import { SheetCards, type ISheetCardsProps } from './SheetCards';

const session = vi.hoisted(() => ({ allowed: true }));
vi.mock('@/lib/session', () => ({ useHasPermission: () => session.allowed }));

const width = { compact: false };

beforeEach(() => {
  session.allowed = true;
  width.compact = false;
  localStorage.clear();
  vi.stubGlobal('matchMedia', () => ({
    matches: width.compact,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  useWorkspaceStore.setState({ tool: 'pointer' });
});

// Свёрнутость живёт и в памяти вкладки: очистки localStorage мало.
afterEach(() => writeStoredNumber('quantor.sheet-card', 1));

const wall = construction({
  id: 'w',
  thickness_nominal_mm: 200,
  source_layers: ['01_КЛАДКА_200'],
});
const picked = {
  ...wall,
  computed: {
    ...wall.computed,
    length_m: 4.9,
    height_mm: 2800,
    thickness_mm: 200,
    wall_area_m2: 14.35,
    volume_m3: 2.87,
  },
};
const data = constructionsRead({
  constructions: [picked],
  openings: [opening({ id: 'd', host_id: 'w', width_mm: 900, door_height_mm: 2100 })],
  totals: [
    {
      kind: 'masonry',
      element: 'construction',
      material: null,
      thickness_mm: 200,
      count: 1,
      length_m: 4.9,
      wall_area_m2: 14.35,
      volume_m3: 2.87,
    },
  ],
});

const LAYERS = ['01_КЛАДКА_200', '03_ДВЕРИ'];

/** Рабочая область листа: только поля, которые читает карточка. */
const cadOf = (side: object, patch: object = {}): IWorkspaceCad =>
  ({
    capture: null,
    zoneCapture: null,
    styleCapture: null,
    zoneEdit: null,
    zoneSplit: null,
    floor3d: null,
    beside: false,
    side: {
      state: 'ready',
      loadError: null,
      viewError: null,
      viewLoading: false,
      view: null,
      ...side,
    },
    ...patch,
  }) as unknown as IWorkspaceCad;

const ready = { status: 'ready', data, notReadyText: null, loadError: null, calculating: false };

const mount = (cad: IWorkspaceCad, patch: Partial<ISheetCardsProps> = {}) => {
  const props: ISheetCardsProps = {
    cad,
    placement: 'float',
    status: SHEET_STATUS.review,
    oldRun: false,
    section: 'ar',
    canRemark: true,
    onFix: vi.fn(),
    onRemark: vi.fn(),
    ...patch,
  };
  return { props, ...render(<SheetCards {...props} />) };
};

describe('карточка «На этом листе»', () => {
  const Live: FC = () => {
    const visibility = useCadLayerVisibility('t', LAYERS);
    const visibleLayers = new Set([0, 1].filter((index) => !visibility.hiddenLayers.has(index)));
    return (
      <SheetCards
        cad={cadOf({
          constructions: ready,
          view: {
            layers: {
              layers: LAYERS,
              visibleLayers,
              onSetLayersHidden: visibility.setLayersHidden,
              onContoursVisible: visibility.setContoursVisible,
              categories: visibility.categories,
            },
          },
        })}
        placement="float"
        status={SHEET_STATUS.review}
        oldRun={false}
        section="ar"
        canRemark
        onFix={vi.fn()}
        onRemark={vi.fn()}
      />
    );
  };

  it('строка скрывает и возвращает слой общего состояния, «Контуры» - все', () => {
    render(<Live />);
    expect(screen.getByText('на проверке')).toBeVisible();
    const row = () => screen.getByRole('button', { name: /^Скрыть: кладка 200 мм/ });
    const contours = () => screen.getByRole('button', { name: /^Скрыть: все контуры/ });
    expect(row()).toHaveAccessibleName('Скрыть: кладка 200 мм, 2,9 м³');
    expect(row()).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(row());
    expect(row()).toHaveAttribute('aria-pressed', 'true');
    expect(contours()).toHaveAttribute('aria-pressed', 'mixed');
    const doors = () => screen.getByRole('button', { name: /^Скрыть: двери/ });
    // Скрыта часть: «Контуры» прячут остальное, а потом возвращают ту же часть.
    fireEvent.click(contours());
    expect(contours()).toHaveAttribute('aria-pressed', 'true');
    expect(doors()).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(contours());
    expect(row()).toHaveAttribute('aria-pressed', 'true');
    expect(doors()).toHaveAttribute('aria-pressed', 'false');
  });

  it('сворачивается и помнит это; на телефоне свёрнута сама по себе', () => {
    const cad = cadOf({ constructions: ready });
    const { unmount } = mount(cad);
    const head = () => screen.getByRole('button', { name: /На этом листе/ });
    expect(head()).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(head());
    expect(screen.getByText('Кладка 200 мм')).not.toBeVisible();
    unmount();
    const again = mount(cad);
    expect(head()).toHaveAttribute('aria-expanded', 'false');
    again.unmount();
    fireEvent.click((mount(cad, { placement: 'sheet' }), head()));
    expect(screen.getByText('Кладка 200 мм')).toBeVisible();
  });

  it.each(['float', 'below3d'] as const)(
    'на планшете (%s) сначала свёрнута и свёрнутость широкого экрана не меняет',
    (placement) => {
      width.compact = true;
      const cad = cadOf({ constructions: ready });
      const head = () => screen.getByRole('button', { name: /На этом листе/ });
      const { unmount } = mount(cad, { placement });
      expect(head()).toHaveAttribute('aria-expanded', 'false');
      fireEvent.click(head());
      expect(head()).toHaveAttribute('aria-expanded', 'true');
      fireEvent.click(head());
      unmount();

      width.compact = false;
      mount(cad);
      expect(head()).toHaveAttribute('aria-expanded', 'true');
    },
  );

  it.each([
    [{ state: 'none' }, 'Лист ещё не посчитан'],
    [{ state: 'loading' }, 'Загружаем данные листа'],
    [{ state: 'error', loadError: 'нет связи' }, 'Данные листа не загрузились: нет связи'],
    [
      {
        constructions: {
          ...ready,
          status: 'not-ready',
          data: null,
          notReadyText: 'Масштаб не найден',
        },
      },
      'Масштаб не найден',
    ],
    [{ constructions: { ...ready, data: constructionsRead() } }, 'Конструкций на листе не найдено'],
  ])('нет данных - причина словами', (side, text) => {
    const { container } = mount(cadOf(side));
    expect(screen.getByText(text)).toBeVisible();
    expect(container.textContent).not.toMatch(/\d/);
  });

  it('расчёт упал - карточка говорит об ошибке, а не «ещё не посчитан»', () => {
    mount(cadOf({ state: 'none' }), { status: SHEET_STATUS.failed });
    expect(screen.getByText('Лист не посчитался. Причина — в «Что случилось»')).toBeVisible();
    expect(screen.queryByText('Лист ещё не посчитан')).toBeNull();
  });

  it('листа нет или на плане рисуют - карточки нет', () => {
    const { container, rerender, props } = mount(cadOf({ state: 'no-sheet' }));
    expect(container).toBeEmptyDOMElement();
    const busy = cadOf({ constructions: ready }, { capture: {} });
    rerender(<SheetCards {...props} cad={busy} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<SheetCards {...props} cad={busy} placement="below3d" />);
    expect(screen.getByText('Кладка 200 мм')).toBeVisible();
  });
});

describe('карточка конструкции', () => {
  const card = (patch: object = {}) => ({
    construction: picked,
    place: [0, 0, 1, 1],
    doors: 1,
    groupCount: 1,
    onClose: vi.fn(),
    ...patch,
  });
  const remarks = (patch: object = {}) => ({ draft: null, onDraftStart: vi.fn(), ...patch });

  it('объём, формула и данные; кнопки ведут в правку и замечание', () => {
    const notes = remarks();
    const { props } = mount(
      cadOf({
        constructions: ready,
        constructionCard: card(),
        view: { layers: null, remarks: notes },
      }),
    );
    expect(screen.getByRole('region', { name: 'Выбрано: Кладка 200 мм' })).toBeVisible();
    expect(screen.getByTestId('selection-total')).toHaveTextContent('2,87 м³');
    expect(screen.getByTestId('selection-formula')).toHaveTextContent(
      '(5,80 × 2,80 − 1,89) × 0,20',
    );
    expect(screen.getByText('Дверь 900×2100').nextSibling).toHaveTextContent('−1,89 м²');
    expect(screen.queryByText('На этом листе')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Исправить' }));
    expect(props.onFix).toHaveBeenCalledWith('constructions');
    fireEvent.click(screen.getByRole('button', { name: 'Замечание' }));
    expect(notes.onDraftStart).toHaveBeenCalledWith([0, 0, 1, 1]);
    expect(props.onRemark).toHaveBeenCalledTimes(1);
  });

  it('места нет или замечание уже начато: кнопка ждёт и говорит почему', () => {
    const side = { constructions: ready, view: { layers: null, remarks: remarks() } };
    const { rerender, props } = mount(cadOf({ ...side, constructionCard: card({ place: null }) }));
    expect(screen.getByRole('button', { name: 'Замечание' })).toBeDisabled();
    expect(screen.getByText('Место конструкции на листе не определено')).toBeVisible();
    rerender(
      <SheetCards
        {...props}
        cad={cadOf({
          ...side,
          constructionCard: card(),
          view: { layers: null, remarks: remarks({ draft: [0, 0, 1, 1] }) },
        })}
      />,
    );
    expect(screen.getByText('Сначала закончите начатое замечание')).toBeVisible();
  });

  it('без права правки и на узком экране «Исправить» нет', () => {
    const cad = cadOf({ constructions: ready, constructionCard: card() });
    session.allowed = false;
    const { unmount } = mount(cad);
    expect(screen.queryByRole('button', { name: 'Исправить' })).toBeNull();
    unmount();
    session.allowed = true;
    width.compact = true;
    mount(cad, { placement: 'sheet' });
    expect(screen.queryByRole('button', { name: 'Исправить' })).toBeNull();
    expect(screen.getByTestId('selection-total')).toHaveTextContent('2,87 м³');
  });

  it('Esc снимает выбор один раз; из поля ввода и при карточке панели - нет', () => {
    const chosen = card();
    const cad = cadOf({ constructions: ready, constructionCard: chosen });
    const { unmount } = mount(cad);
    const field = document.body.appendChild(document.createElement('input'));
    fireEvent.keyDown(field, { key: 'Escape' });
    expect(chosen.onClose).not.toHaveBeenCalled();
    expect(fireEvent.keyDown(document.body, { key: 'Escape' })).toBe(false);
    expect(chosen.onClose).toHaveBeenCalledTimes(1);
    unmount();
    field.remove();
    // Настоящая карточка панели рядом: выбор снимает она, второго вызова нет.
    mount(cad);
    render(
      <ConstructionCard {...(chosen as unknown as ComponentProps<typeof ConstructionCard>)} />,
    );
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(chosen.onClose).toHaveBeenCalledTimes(2);
  });

  it('крестик с клавиатуры: фокус остаётся у карточки листа', () => {
    const Live: FC = () => {
      const [open, setOpen] = useState(true);
      const chosen = card({
        onClose: (after?: () => void) => {
          setOpen(false);
          after?.();
        },
      });
      return (
        <SheetCards
          cad={cadOf({ constructions: ready, constructionCard: open ? chosen : null })}
          placement="float"
          status={null}
          oldRun={false}
          section={null}
          canRemark={false}
          onFix={vi.fn()}
          onRemark={vi.fn()}
        />
      );
    };
    render(<Live />);
    fireEvent.click(screen.getByRole('button', { name: 'Снять выбор' }), { detail: 0 });
    expect(screen.getByRole('region', { name: 'На этом листе' })).toBeVisible();
    expect(screen.getByTestId('sheet-cards')).toHaveFocus();
  });

  it('карточка приостановлена - на её месте лист', () => {
    mount(cadOf({ constructions: ready, constructionCard: card({ suspended: true }) }));
    expect(screen.getByRole('region', { name: 'На этом листе' })).toBeVisible();
  });
});

describe('лист КР', () => {
  const sheet = {
    areas_m2: {},
    counts: { slab: 1, wall: 12 },
    has_masks: true,
    scale_confirmed: false,
    page_index: 1,
  } as unknown as CadMonolithSheetRead;
  const monolith = (patch: object = {}) => ({
    sheet,
    visible: true,
    onVisibleChange: vi.fn(),
    layers: DEFAULT_MONOLITH_VISIBLE_LAYERS,
    onToggleLayer: vi.fn(),
    masks: {
      elements: [
        { id: 's', element_class: 'slab', area_m2: 612.4, details: { mm: 200 }, polygons_pt: [] },
        { id: 'p', element_class: 'pillar', details: { b_mm: 300, h_mm: 1200 }, polygons_pt: [] },
      ],
    },
    masksLoading: false,
    masksError: null,
    focusId: '',
    onFocusMask: vi.fn(),
    ...patch,
  });

  it('число контуров, причина без м³, глаз строки и всех контуров', () => {
    const state = monolith();
    mount(cadOf({ monolith: state }), { section: 'kr' });
    fireEvent.click(screen.getByRole('button', { name: 'Скрыть: стены, 12 шт.' }));
    expect(state.onToggleLayer).toHaveBeenCalledWith('wall');
    fireEvent.click(screen.getByRole('button', { name: /^Скрыть: все контуры/ }));
    expect(state.onVisibleChange).toHaveBeenCalledWith(false);
    expect(screen.getByText(/Масштаб листа не подтверждён/)).toBeVisible();
  });

  it('контуры скрыты - строки ждут, «Контуры» возвращают', () => {
    mount(cadOf({ monolith: monolith({ visible: false }) }), { section: 'kr' });
    expect(screen.getByRole('button', { name: 'Скрыть: стены, 12 шт.' })).toBeDisabled();
    expect(screen.getByRole('button', { name: /^Скрыть: все контуры/ })).toBeEnabled();
  });

  it('на листе АР главные - конструкции АР, а не контуры КР', () => {
    mount(cadOf({ monolith: monolith(), constructions: ready }));
    expect(screen.getByText('Кладка 200 мм')).toBeVisible();
    expect(screen.queryByText('Стены')).toBeNull();
  });

  it('выбранный контур: площадь движка, толщина, снятие выбора', () => {
    const state = monolith({ focusId: 's' });
    const { props } = mount(cadOf({ monolith: state }), { section: 'kr' });
    expect(screen.getByTestId('selection-total')).toHaveTextContent('612,40 м²');
    expect(screen.getByText('200 мм')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Исправить' }));
    expect(props.onFix).toHaveBeenCalledWith('review');
    fireEvent.click(screen.getByRole('button', { name: 'Снять выбор' }));
    expect(state.onFocusMask).toHaveBeenCalledWith('');
  });

  it('площади у контура нет - причина словами', () => {
    mount(cadOf({ monolith: monolith({ focusId: 'p' }) }), { section: 'kr' });
    expect(screen.queryByTestId('selection-total')).toBeNull();
    expect(screen.getByText(/масштаб листа не подтверждён/)).toBeVisible();
    expect(screen.getByText('300×1200 мм')).toBeVisible();
  });
});
