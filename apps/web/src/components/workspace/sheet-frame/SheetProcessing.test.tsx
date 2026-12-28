import type { CadMonolithSheetRead } from '@quantor/api-client';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { useState, type FC } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/queries', () => ({ useFeatures: () => ({ 'takeoff.manual': true }) }));
vi.mock('@/lib/cad/sheet-queries', () => ({
  useSheetCalibrationStates: (sheets: readonly { page_index: number }[]) =>
    new Map(sheets.map((sheet) => [sheet.page_index, 'calibrated'])),
}));
vi.mock('@/lib/cad/queries', () => ({
  useCreateCadJob: () => ({ mutate: vi.fn(), isPending: false }),
}));

import {
  pipelineOfSheet,
  pipelineSheet,
  pipelineView,
  stage,
} from '@/components/workspace/cad/pipeline-fixtures';
import { useWorkspaceStore } from '@/store/workspace';

import { sheetProcessOf } from './processing';
import { SheetProcessing, type ISheetProcessingProps } from './SheetProcessing';

const monolithSheet = (patch: Partial<CadMonolithSheetRead> = {}): CadMonolithSheetRead => ({
  id: 'm1',
  revision_id: 'r1',
  page_index: 3,
  title: 'План типового этажа',
  sheet_kind: 'horizontal',
  extraction_mode: 'revit_raster_tiles',
  elevation_m: 3.3,
  building_keys: ['К1'],
  has_masks: true,
  mask_status: 'ready',
  qa_notes: [],
  counts: { column: 12 },
  areas_m2: { slab: 420.5 },
  updated_at: '2026-12-07T10:00:00Z',
  ...patch,
});

/** Лист на шаге «Принять трассы»: лист посчитан, поэтому есть «Посчитать заново». */
const routesReviewSheet = () =>
  pipelineSheet({
    views: [
      pipelineView({ approved: true, routes: stage({ job_id: 'rt1', job_type: 'cad_mep_route' }) }),
    ],
  });

describe('подробность к состоянию листа', () => {
  it.each([
    ['трассы', routesReviewSheet(), 'Нужно: принять трассы'],
    ['лист', pipelineSheet(), 'Нужно: принять лист'],
    [
      'ошибка',
      pipelineSheet({ convert: stage({ status: 'failed' }), views: [], state: 'failed' }),
      'Ошибка: контуры чертежа',
    ],
  ])('%s', (_name, sheet, detail) => {
    expect(sheetProcessOf(pipelineOfSheet(sheet), null, false).detail).toBe(detail);
  });

  it.each([
    ['running', true],
    ['queued', false],
    ['succeeded', false],
  ] as const)('этап %s: идёт прямо сейчас - %s', (status, busy) => {
    const sheet = pipelineSheet({ convert: stage({ status }), views: [], state: 'running' });
    expect(sheetProcessOf(pipelineOfSheet(sheet), null, false).busy).toBe(busy);
  });

  it('решают контуры КР: этапы расчёта листа к состоянию не относятся', () => {
    const approved = monolithSheet({ mask_status: 'approved' });
    expect(sheetProcessOf(pipelineOfSheet(pipelineSheet()), approved, false)).toEqual({
      byMask: true,
      volumeOnly: false,
      busy: false,
      detail: null,
    });
    // Строка КР без контуров расчёт листа не перекрывает.
    const empty = monolithSheet({ mask_status: 'failed', has_masks: false });
    expect(sheetProcessOf(pipelineOfSheet(pipelineSheet()), empty, true).byMask).toBe(false);
    // Лист не считали, идёт задание тома.
    const pending = monolithSheet({ mask_status: 'pending', has_masks: false });
    expect(sheetProcessOf(pipelineOfSheet(null), pending, true)).toMatchObject({
      byMask: true,
      busy: true,
    });
  });

  it('лист тома КР: расчёт по листам не запускали, шаги к нему не относятся', () => {
    const idle = pipelineSheet({ state: 'idle', convert: null, views: [] });
    const pending = monolithSheet({ mask_status: 'pending', has_masks: false });
    for (const sheet of [null, idle])
      for (const mask of [monolithSheet(), pending])
        expect(sheetProcessOf(pipelineOfSheet(sheet), mask, false)).toMatchObject({
          volumeOnly: true,
          detail: null,
        });
    // Расчёт уже был, строки КР нет или конвейер ещё не прочитан - не лист тома.
    expect(sheetProcessOf(pipelineOfSheet(pipelineSheet()), pending, false).volumeOnly).toBe(false);
    expect(sheetProcessOf(pipelineOfSheet(idle), null, false).volumeOnly).toBe(false);
    const loading = pipelineOfSheet(null, { isPending: true });
    expect(sheetProcessOf(loading, pending, false).volumeOnly).toBe(false);
  });
});

const CONVERT = {
  projectId: 'p1',
  revisionId: 'r1',
  sheetId: 's2',
  pageIndex: 2,
  onCalibrate: vi.fn(),
  onJobCreated: vi.fn(),
};

const Harness: FC<Partial<ISheetProcessingProps>> = (props) => {
  const [anchor, setAnchor] = useState<HTMLButtonElement | null>(null);
  const [open, setOpen] = useState(true);
  return (
    <>
      <button ref={setAnchor} type="button" onClick={() => setOpen((now) => !now)}>
        кнопка
      </button>
      {anchor && open && (
        <SheetProcessing
          pipeline={pipelineOfSheet(pipelineSheet())}
          convert={CONVERT}
          openablePanels={['mep', 'constructions']}
          detail="Нужно: принять лист"
          volumeOnly={false}
          canEdit
          onOpenPanel={vi.fn()}
          {...props}
          anchor={anchor}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
};
const popover = () => screen.queryByRole('dialog', { name: 'Обработка листа' });
const anchor = () => screen.getByRole('button', { name: 'кнопка' });

describe('окно «Обработка листа»', () => {
  beforeEach(() => {
    useWorkspaceStore.setState({ mode: 'cad', tool: 'pointer' });
  });

  it('открывается с фокусом внутри: подробность и шаги', () => {
    render(<Harness />);
    expect(popover()).toHaveFocus();
    expect(screen.getByTestId('pipeline-detail')).toHaveTextContent('Нужно: принять лист');
    expect(
      within(popover() as HTMLElement).getByRole('list', { name: 'Шаги обработки листа' }),
    ).toBeInTheDocument();
  });

  it('лист тома КР: шагов и запуска нет, сказано, где строят том', () => {
    render(<Harness pipeline={pipelineOfSheet(null)} detail={null} volumeOnly />);
    expect(popover()).toHaveTextContent('Лист КР строится вместе со всем томом');
    expect(popover()).toHaveTextContent('блок «Расчёт листов»');
    expect(screen.queryByRole('list', { name: 'Шаги обработки листа' })).toBeNull();
    // Только крестик.
    expect(within(popover() as HTMLElement).getAllByRole('button')).toHaveLength(1);
  });

  it.each([
    ['Профиль оформления', 'style'],
    ['Задания документа', 'jobs'],
  ])('«%s» открывается из инструментов документа', (label, id) => {
    const onOpenPanel = vi.fn();
    render(<Harness openablePanels={[id]} onOpenPanel={onOpenPanel} />);
    fireEvent.click(screen.getByText('Инструменты документа'));
    fireEvent.click(screen.getByRole('button', { name: label }));
    expect(onOpenPanel).toHaveBeenCalledWith(id);
  });

  it('«Проверить трассы» открывает раздел «mep»', () => {
    const onOpenPanel = vi.fn();
    render(<Harness pipeline={pipelineOfSheet(routesReviewSheet())} onOpenPanel={onOpenPanel} />);
    fireEvent.click(screen.getByRole('button', { name: 'Проверить трассы' }));
    expect(onOpenPanel).toHaveBeenCalledWith('mep');
  });

  it('повторное нажатие на кнопку закрывает окно, а не открывает заново', () => {
    render(<Harness />);
    fireEvent.pointerDown(anchor());
    expect(popover()).toBeInTheDocument();
    fireEvent.click(anchor());
    expect(popover()).toBeNull();
  });

  it.each([
    ['Esc', () => fireEvent.keyDown(document, { key: 'Escape' })],
    ['крестик', () => fireEvent.click(screen.getByRole('button', { name: 'Закрыть' }))],
  ])('%s закрывает и возвращает фокус кнопке', (_name, act_) => {
    render(<Harness />);
    act_();
    expect(popover()).toBeNull();
    expect(anchor()).toHaveFocus();
  });

  it('нажатие вне окна закрывает его, внутри - нет', () => {
    render(<Harness />);
    fireEvent.pointerDown(within(popover() as HTMLElement).getByText('Обработка листа'));
    expect(popover()).toBeInTheDocument();
    fireEvent.pointerDown(document.body);
    expect(popover()).toBeNull();
  });

  it('подтверждение «Посчитать заново»: Esc и нажатия внутри него окно не закрывают', () => {
    render(<Harness pipeline={pipelineOfSheet(routesReviewSheet())} />);
    fireEvent.click(screen.getByRole('button', { name: 'Посчитать заново' }));
    const confirm = screen.getByRole('dialog', { name: 'Посчитать лист заново?' });
    fireEvent.pointerDown(within(confirm).getByText(/Лист будет посчитан/));
    expect(popover()).toBeInTheDocument();
    // Подложка диалога лежит вне него и вне окна обработки: тоже не «вне».
    fireEvent.pointerDown(confirm.parentElement as HTMLElement);
    expect(popover()).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(popover()).toBeInTheDocument();
  });

  it('включение инструмента «Масштаб» закрывает окно; уже включённый - нет', () => {
    const { unmount } = render(<Harness />);
    act(() => useWorkspaceStore.setState({ tool: 'scale' }));
    expect(popover()).toBeNull();
    unmount();
    render(<Harness />);
    expect(popover()).toBeInTheDocument();
  });
});
