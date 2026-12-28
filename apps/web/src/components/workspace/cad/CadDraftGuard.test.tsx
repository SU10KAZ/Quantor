import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type * as ApiClient from '@quantor/api-client';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState, type FC } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { diagnostics } from '@/components/cad/viewer/fixtures';
import { construction, constructionsRead } from '@/lib/cad/constructions-fixtures';
import { resetStoredNumbers } from '@/lib/cad/useStoredNumber';
import { coverage } from '@/lib/cad/vor-fixtures';
import { Camera } from '@/lib/viewer/camera';
import { useWorkspaceStore } from '@/store/workspace';

const mocks = vi.hoisted(() => ({ read: vi.fn(), vorDocs: vi.fn(), vorCoverage: vi.fn() }));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof ApiClient>()),
  readCadConstructions: mocks.read,
  listCadVorDocuments: mocks.vorDocs,
  readCadVorCoverage: mocks.vorCoverage,
}));
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams() }));
vi.mock('@/lib/session', () => ({ useHasPermission: () => true }));
vi.mock('./CadOutlineReviewPanel', () => ({ CadOutlineReviewPanel: () => null }));
vi.mock('./CadAiReviewPanel', () => ({ CadAiReviewPanel: () => null }));
vi.mock('./WorkspaceCadSheetTab', () => ({ WorkspaceCadSheetTab: () => null }));
vi.mock('@/components/cad/viewer/CadLayersPanel', () => ({ CadLayersPanel: () => null }));

import { EditModeToggle } from './EditModeToggle';
import type { IWorkspaceCadSideProps, IWorkspaceCadView } from './types';
import { useCadEditControls, useCadSideMode } from './useCadEditMode';
import { useWorkspaceCadConstructions } from './useWorkspaceCadConstructions';
import { WorkspaceCadSide } from './WorkspaceCadSide';

const PARAMS = {
  projectId: 'p1',
  revisionId: 'r1',
  jobId: 'j1',
  attempt: 1,
  pageIndex: 0,
  view: 1,
};
const camera = new Camera();
const VIEW = {
  diagnostics: diagnostics(),
  layers: {},
  mep: null,
  remarks: null,
} as unknown as IWorkspaceCadView;

const Sheet: FC = () => {
  const mode = useCadSideMode('zones');
  const constructions = useWorkspaceCadConstructions({
    params: PARAMS,
    frame: { originX: 100, originY: 500, mmPerPt: 10 },
    pageSize: { width: 1000, height: 1000 },
    camera,
    load: true,
    active: true,
    blocked: false,
    guardDrafts: mode.draftGuard.guard,
  });
  const side: IWorkspaceCadSideProps = {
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
    zones: null,
    constructions: constructions.side,
    constructionCard: constructions.card,
  };
  const controls = useCadEditControls({
    mode,
    side,
    shown: true,
    approvalPending: false,
  });
  const [, rerender] = useState(0);
  const run = (action: () => void) => () => {
    action();
    rerender((n) => n + 1);
  };
  const ids = [...constructions.selection.selectedIds].join(',');
  return (
    <>
      <button type="button" onClick={run(() => constructions.picker?.onPick('a'))}>
        план: a
      </button>
      <button type="button" onClick={run(() => constructions.picker?.onPick('b'))}>
        план: b
      </button>
      <button type="button" onClick={run(() => constructions.picker?.onPick(null))}>
        план: пусто
      </button>
      <button type="button" onClick={run(() => constructions.selection.onSelectConstruction('b'))}>
        3D: b
      </button>
      <button type="button" onClick={run(() => constructions.side?.onSelectGroup('g', ['b']))}>
        свод: группа
      </button>
      {controls.toggle && <EditModeToggle {...controls.toggle} />}
      <p data-testid="selected">{ids}</p>
      <WorkspaceCadSide
        {...side}
        sideTab={controls.sideTab}
        onSideTabChange={controls.onSideTabChange}
        edit={controls.side}
      />
    </>
  );
};

const button = (name: string) => screen.getByRole('button', { name });
const card = () => screen.queryByTestId('construction-card');
const selected = () => screen.getByTestId('selected').textContent;
const material = () => screen.getByLabelText('Материал');
const level = () => screen.getByLabelText('Высота этажа, мм', { selector: 'input' });
const unloadBlocked = () => {
  const event = new Event('beforeunload', { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
};

const mount = async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Sheet />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(mocks.read).toHaveBeenCalled());
  await act(async () => {});
  fireEvent.click(screen.getByRole('tab', { name: 'Конструкции' }));
  await screen.findByTestId('constructions-panel');
  fireEvent.click(button('план: a'));
  expect(selected()).toBe('a');
};

/** Пути ухода от карточки: действие и что должно получиться после «Не сохранять». */
const PATHS: readonly (readonly [string, () => void, string])[] = [
  ['другая конструкция на плане', () => fireEvent.click(button('план: b')), 'b'],
  ['щелчок по пустому месту', () => fireEvent.click(button('план: пусто')), ''],
  ['другая конструкция в 3D', () => fireEvent.click(button('3D: b')), 'b'],
  ['группа в своде списка', () => fireEvent.click(button('свод: группа')), 'b'],
  ['крестик карточки', () => fireEvent.click(button('Закрыть карточку')), ''],
  ['Esc вне поля', () => fireEvent.keyDown(document.body, { key: 'Escape' }), ''],
];

describe('страж несохранённого: выбор конструкции', () => {
  beforeEach(() => {
    resetStoredNumbers();
    useWorkspaceStore.setState({ rightCollapsed: false, tool: 'pointer' });
    mocks.read.mockReset().mockResolvedValue({
      data: constructionsRead({
        constructions: [construction({ id: 'a' }), construction({ id: 'b' })],
      }),
    });
    mocks.vorDocs.mockResolvedValue({ data: [] });
    mocks.vorCoverage.mockResolvedValue({ data: coverage({ has_vor: false }) });
  });

  describe.each(PATHS)('%s', (_name, leave, after) => {
    it('«Остаться» не меняет ничего', async () => {
      await mount();
      fireEvent.change(material(), { target: { value: 'aerated_concrete' } });
      leave();
      expect(screen.getByRole('dialog')).toHaveTextContent('параметры конструкции');
      fireEvent.click(button('Остаться в правке'));
      expect(selected()).toBe('a');
      expect(material()).toHaveValue('aerated_concrete');
    });

    it('«Не сохранять» выполняет действие и бросает черновик', async () => {
      await mount();
      fireEvent.change(material(), { target: { value: 'aerated_concrete' } });
      leave();
      fireEvent.click(button('Не сохранять'));
      expect(selected()).toBe(after);
      if (after === 'b' && card() !== null) expect(material()).toHaveValue('');
      expect(unloadBlocked()).toBe(false);
    });

    it('без черновика действие выполняется сразу', async () => {
      await mount();
      leave();
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(selected()).toBe(after);
    });
  });

  it('несохранённые высоты смене выбора не мешают и остаются в поле', async () => {
    await mount();
    fireEvent.change(level(), { target: { value: '3200' } });
    fireEvent.click(button('план: b'));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(selected()).toBe('b');
    expect(level()).toHaveValue('3200');
  });

  it('закрытие и обновление страницы спрашивают, только пока черновик есть', async () => {
    await mount();
    expect(unloadBlocked()).toBe(false);
    fireEvent.change(material(), { target: { value: 'aerated_concrete' } });
    expect(unloadBlocked()).toBe(true);
    fireEvent.change(material(), { target: { value: '' } });
    expect(unloadBlocked()).toBe(false);
  });

  it('после «Сохранить» фокус на «Параметрах», а не на странице', async () => {
    await mount();
    fireEvent.change(material(), { target: { value: 'aerated_concrete' } });
    const save = button('Сохранить');
    save.focus();
    fireEvent.click(save);
    expect(screen.getByText('Параметры').closest('summary')).toHaveFocus();
  });

  it('отправка клавишей Enter из поля фокус с поля не уводит', async () => {
    await mount();
    fireEvent.change(material(), { target: { value: 'aerated_concrete' } });
    material().focus();
    fireEvent.submit(screen.getByRole('form', { name: 'Параметры конструкции' }));
    expect(material()).toHaveFocus();
  });

  it('кнопка «Применить ко всем» переносит подпись, а не обрезает её', async () => {
    await mount();
    const bulk = screen.getByRole('button', { name: /Применить ко всем/ });
    expect(bulk).toHaveClass('whitespace-normal!', 'h-auto!', 'max-w-full');
  });
});
