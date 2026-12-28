import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { sourceCalc, sourceDetail } from './fixtures';
import { MARKS_LIMIT, SourceSheetPanel, VIEW_LINKS_LIMIT } from './SourceSheetPanel';
import type { ISourcePanel } from './useWorkspaceSources';

const scroll = vi.fn();
beforeAll(() => {
  // jsdom не реализует scrollIntoView.
  Element.prototype.scrollIntoView = scroll;
});
beforeEach(() => scroll.mockClear());

const panel = (patch: Partial<ISourcePanel> = {}): ISourcePanel => ({
  detail: sourceDetail(),
  isPending: false,
  isError: false,
  error: null,
  onRetry: vi.fn(),
  overlayOn: true,
  onOverlayChange: vi.fn(),
  hiddenCalcs: new Set<string>(),
  onCalcVisible: vi.fn(),
  selectedMarkId: null,
  onSelectMark: vi.fn(),
  ...patch,
});

const many = sourceDetail({
  calcs: [
    sourceCalc({
      marks: Array.from({ length: MARKS_LIMIT + 5 }, (_, index) => ({
        area_pt: [0, 0, 1, 1],
        text: `Щит ${index + 1}`,
        codes: [],
        ids: [],
      })),
    }),
  ],
});

describe('SourceSheetPanel', () => {
  it('лист, планы, строки с основанием по раскрытию и ссылка на расчёт', async () => {
    render(<SourceSheetPanel projectId="p1" panel={panel()} />);
    expect(screen.getByRole('heading', { name: 'План 2 этажа' })).toBeInTheDocument();
    expect(screen.getByText('План')).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Планы на листе' })).toHaveTextContent('Секция 1');
    expect(screen.getByRole('cell', { name: /1\s234,5 м/ })).toBeInTheDocument();
    expect(screen.queryByText(/Основание/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Кабель ВВГнг' }));
    expect(screen.getByText('Основание: по трассам · с запасом на разделку')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Открыть расчёт' })).toHaveAttribute(
      'href',
      '/projects/p1/calcs?calc=calc-1&version=v-1',
    );
  });

  it('ссылка на этаж в 3D: один вид - одна, несколько - с подписями и «ещё N»', async () => {
    const view = (n: number) => ({ view_key: `r1:0:${n}`, label: `К1 · ${n} этаж` });
    const { rerender } = render(
      <SourceSheetPanel projectId="p1" panel={panel()} views={[view(1), view(1)]} />,
    );
    expect(screen.getByRole('link', { name: 'Открыть этаж в 3D' })).toHaveAttribute(
      'href',
      '/projects/p1/building3d?source=mep&view_key=r1%3A0%3A1',
    );
    const detail = panel().detail!;
    const mech = {
      ...detail,
      calcs: detail.calcs.map((calc) => ({ ...calc, discipline: 'mech' as const })),
    };
    rerender(<SourceSheetPanel projectId="p1" panel={panel({ detail: mech })} views={[view(1)]} />);
    expect(screen.getByRole('link', { name: 'Открыть этаж в 3D' })).toHaveAttribute(
      'href',
      '/projects/p1/building3d?view_key=r1%3A0%3A1',
    );
    rerender(
      <SourceSheetPanel
        projectId="p1"
        panel={panel()}
        views={Array.from({ length: VIEW_LINKS_LIMIT + 2 }, (_, index) => view(index + 1))}
      />,
    );
    expect(screen.getAllByRole('link', { name: /— 3D$/ })).toHaveLength(VIEW_LINKS_LIMIT);
    await userEvent.click(screen.getByRole('button', { name: 'ещё 2' }));
    expect(screen.getByRole('link', { name: 'К1 · 6 этаж — 3D' })).toBeInTheDocument();
  });

  it('отметка выбирается нажатием; флажки расчёта и листа; раздел сворачивается', async () => {
    const actions = panel();
    render(<SourceSheetPanel projectId="p1" panel={actions} />);
    await userEvent.click(screen.getByRole('button', { name: 'ЩЭ-1' }));
    expect(actions.onSelectMark).toHaveBeenCalledWith('v-1:0');
    await userEvent.click(screen.getByRole('checkbox', { name: /Показывать на листе/ }));
    expect(actions.onCalcVisible).toHaveBeenCalledWith('calc-1', false);
    await userEvent.click(screen.getByRole('checkbox', { name: 'Отметки листа' }));
    expect(actions.onOverlayChange).toHaveBeenCalledWith(false);
    await userEvent.click(screen.getByRole('button', { name: /Силовые сети/ }));
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('без геометрии и отметок флажка расчёта нет', () => {
    const empty = sourceDetail({ calcs: [sourceCalc({ marks: [], polylines: [] })] });
    render(<SourceSheetPanel projectId="p1" panel={panel({ detail: empty })} />);
    expect(screen.queryByRole('checkbox', { name: /Показывать на листе/ })).toBeNull();
  });

  it('длинный список свёрнут, «Показать все» раскрывает', async () => {
    render(<SourceSheetPanel projectId="p1" panel={panel({ detail: many })} />);
    const list = screen.getByRole('list', { name: /Отметки:/ });
    expect(within(list).getAllByRole('button')).toHaveLength(MARKS_LIMIT);
    await userEvent.click(screen.getByRole('button', { name: `Показать все ${MARKS_LIMIT + 5}` }));
    expect(within(list).getAllByRole('button')).toHaveLength(MARKS_LIMIT + 5);
  });

  it('выбранная на чертеже раскрывает раздел и весь список и прокручивается', async () => {
    const { rerender } = render(
      <SourceSheetPanel projectId="p1" panel={panel({ detail: many })} />,
    );
    await userEvent.click(screen.getByRole('button', { name: /Силовые сети/ }));
    rerender(
      <SourceSheetPanel
        projectId="p1"
        panel={panel({ detail: many, selectedMarkId: `v-1:${MARKS_LIMIT + 2}` })}
      />,
    );
    expect(screen.getByRole('button', { name: `Щит ${MARKS_LIMIT + 3}` })).toHaveAttribute(
      'aria-current',
      'true',
    );
    expect(scroll).toHaveBeenCalled();
  });

  it('больше трёх расчётов - разделы свёрнуты с итогом в шапке, выбор раскрывает', () => {
    const calcs = [1, 2, 3, 4].map((n) =>
      sourceCalc({ calc_id: `c${n}`, version_id: `v${n}`, title: `Расчёт ${n}` }),
    );
    const detail = sourceDetail({ calcs });
    const { rerender } = render(<SourceSheetPanel projectId="p1" panel={panel({ detail })} />);
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.getAllByText('строк: 1 · мест: 2')).toHaveLength(4);
    rerender(<SourceSheetPanel projectId="p1" panel={panel({ detail, selectedMarkId: 'v3:1' })} />);
    expect(screen.getAllByRole('table')).toHaveLength(1);
    expect(screen.getByRole('button', { name: 'ЩЭ-1.1' })).toHaveAttribute('aria-current', 'true');
  });

  it('одинаковые отметки - одной строкой, нажатия перебирают по кругу', async () => {
    const detail = sourceDetail({
      calcs: [
        sourceCalc({
          marks: ['ЩЭ', 'ЩЭ', 'ЩЭ'].map((text) => ({
            area_pt: [0, 0, 1, 1],
            text,
            codes: [],
            ids: [],
          })),
        }),
      ],
    });
    const actions = panel({ detail });
    const { rerender } = render(<SourceSheetPanel projectId="p1" panel={actions} />);
    expect(screen.getByRole('heading', { name: 'Места на листе: 3' })).toBeInTheDocument();
    const list = screen.getByRole('list', { name: /Отметки:/ });
    expect(within(list).getAllByRole('button')).toHaveLength(1);
    await userEvent.click(screen.getByRole('button', { name: /ЩЭ\s*×3/ }));
    expect(actions.onSelectMark).toHaveBeenLastCalledWith('v-1:0');
    rerender(<SourceSheetPanel projectId="p1" panel={{ ...actions, selectedMarkId: 'v-1:2' }} />);
    await userEvent.click(screen.getByRole('button', { name: /ЩЭ\s*3 из 3/ }));
    expect(actions.onSelectMark).toHaveBeenLastCalledWith('v-1:0');
  });

  it('загрузка и ошибка', async () => {
    const { container, rerender } = render(
      <SourceSheetPanel projectId="p1" panel={panel({ detail: null, isPending: true })} />,
    );
    expect(container).not.toBeEmptyDOMElement();
    const failed = panel({ detail: null, isError: true });
    rerender(<SourceSheetPanel projectId="p1" panel={failed} />);
    expect(screen.getByText('Данные листа не загрузились')).toBeInTheDocument();
  });
});
