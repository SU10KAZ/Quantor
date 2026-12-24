import * as client from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { construction, constructionsRead } from '@/lib/cad/constructions-fixtures';
import { floor3dFixture } from '@/lib/cad/floor3d-fixtures';
import type { ICadViewParams } from '@/lib/cad/view-queries';

import { CadFloor3dView, type ICadFloor3dViewProps } from './CadFloor3dView';

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readCadFloor3D: vi.fn(),
  readCadConstructions: vi.fn(),
  readCadProjectLevels: vi.fn(),
}));

// Холст three.js в jsdom не нужен: подставка отдаёт щелчки по стене, плите, перемычке и пустоте.
vi.mock('./CadFloor3dCanvas', () => ({
  CadFloor3dCanvas: ({
    onPick,
    onMove,
    selectedIds,
    selected,
    hiddenCategories,
  }: {
    onPick: (pick: unknown, anchor: unknown) => void;
    onMove: () => void;
    selectedIds: ReadonlySet<string>;
    selected: { id: string } | null;
    hiddenCategories?: ReadonlySet<string>;
  }) => (
    <div
      data-testid="canvas"
      data-ids={[...selectedIds].join(',')}
      data-local={selected?.id ?? ''}
      data-hidden={[...(hiddenCategories ?? [])].join(',')}
    >
      <button
        type="button"
        onClick={() => onPick({ kind: 'prism', category: 'masonry', id: 'w1' }, { x: 20, y: 20 })}
      >
        стена
      </button>
      <button
        type="button"
        onClick={() => onPick({ kind: 'prism', category: 'slab', id: 'slab' }, { x: 20, y: 20 })}
      >
        плита
      </button>
      <button
        type="button"
        onClick={() => onPick({ kind: 'prism', category: 'lintel', id: 'o1' }, { x: 20, y: 20 })}
      >
        перемычка
      </button>
      <button
        type="button"
        onClick={() =>
          onPick({ kind: 'prism', category: 'frame_partition', id: 'w3' }, { x: 20, y: 20 })
        }
      >
        перегородка
      </button>
      <button type="button" onClick={() => onPick(null, { x: 1, y: 1 })}>
        пустота
      </button>
      <button type="button" onClick={onMove}>
        камера
      </button>
    </div>
  ),
}));

const params: ICadViewParams = {
  projectId: 'p1',
  revisionId: 'r1',
  jobId: 'j1',
  attempt: 1,
  pageIndex: 2,
  view: 1,
};

const mount = (props: Partial<ICadFloor3dViewProps> = {}) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <CadFloor3dView params={params} {...props} />
    </QueryClientProvider>,
  );
};

// Первый рендер файла платит за холодный импорт модулей: ждём дольше стандартной секунды.
const button = (name: string) => screen.findByRole('button', { name }, { timeout: 5000 });

const ok = <T,>(data: T) => Promise.resolve({ data });

beforeEach(() => {
  vi.mocked(client.readCadFloor3D).mockImplementation(() => ok(floor3dFixture()) as never);
  vi.mocked(client.readCadProjectLevels).mockImplementation(
    () => ok({ slab_thickness_mm: null, slab_source_ref: null, updated_at: null }) as never,
  );
  vi.mocked(client.readCadConstructions).mockImplementation(
    () => ok({ constructions: [] }) as never,
  );
});

describe('3D-вид: общий выбор конструкций', () => {
  it('клик по плите выделяет её id slab и открывает плашку; плиты нет среди конструкций - «Плита не посчитана»', async () => {
    const onSelect = vi.fn();
    mount({ onSelectConstruction: onSelect, selectedIds: new Set(['slab']) });
    fireEvent.click(await button('плита'));
    expect(onSelect).toHaveBeenCalledWith('slab');
    const dialog = await screen.findByRole('dialog', { name: 'Плита перекрытия' });
    expect(dialog).toHaveTextContent('Плита не посчитана');
    expect(dialog).not.toHaveTextContent('0');
  });

  it('плашка плиты из двух частей: площадь и объём - сумма частей slab и slab-2', async () => {
    const slab = construction({ id: 'slab', kind: 'floor_slab' });
    const part = (id: string, area: number, volume: number) => ({
      ...slab,
      id,
      computed: { ...slab.computed, area_m2: area, thickness_mm: 200, volume_m3: volume },
    });
    vi.mocked(client.readCadConstructions).mockImplementation(
      () =>
        ok({
          ...constructionsRead(),
          constructions: [part('slab', 50, 10), part('slab-2', 8.5, 1.7)],
        }) as never,
    );
    mount({ onSelectConstruction: vi.fn(), selectedIds: new Set(['slab']) });
    fireEvent.click(await button('плита'));
    const dialog = await screen.findByRole('dialog', { name: 'Плита перекрытия' });
    await vi.waitFor(() => expect(dialog).toHaveTextContent('58,5 м²'));
    expect(dialog).toHaveTextContent('11,7 м³');
  });

  it('без панели плашка плиты: площадь, толщина и объём из конструкции slab', async () => {
    const slab = construction({ id: 'slab', kind: 'floor_slab' });
    vi.mocked(client.readCadConstructions).mockImplementation(
      () =>
        ok({
          ...constructionsRead(),
          constructions: [
            {
              ...slab,
              computed: { ...slab.computed, area_m2: 58.5, thickness_mm: 200, volume_m3: 11.7 },
            },
          ],
        }) as never,
    );
    mount();
    fireEvent.click(await button('плита'));
    const dialog = await screen.findByRole('dialog', { name: 'Плита перекрытия' });
    await vi.waitFor(() => expect(dialog).toHaveTextContent('58,5 м²'));
    expect(dialog).toHaveTextContent('200 мм');
    expect(dialog).toHaveTextContent('11,7 м³');
  });

  it('плита из одной части при открытой панели: величины в карточке справа, плашки нет', async () => {
    const onSelect = vi.fn();
    vi.mocked(client.readCadConstructions).mockImplementation(
      () =>
        ok({
          ...constructionsRead(),
          constructions: [construction({ id: 'slab', kind: 'floor_slab' })],
        }) as never,
    );
    mount({ onSelectConstruction: onSelect, selectedIds: new Set(['slab']), panelCardId: 'slab' });
    fireEvent.click(await button('плита'));
    expect(onSelect).toHaveBeenCalledWith('slab');
    await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });

  it('Esc в поле ввода выбор не снимает: он относится к полю карточки справа', async () => {
    const onSelect = vi.fn();
    mount({ onSelectConstruction: onSelect, selectedIds: new Set(['w1']) });
    await button('стена');
    const field = document.body.appendChild(document.createElement('input'));
    fireEvent.keyDown(field, { key: 'Escape' });
    expect(onSelect).not.toHaveBeenCalled();
    field.remove();
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(onSelect).toHaveBeenCalledWith(null);
  });

  it('рядом с планом Esc во время рисования на плане выбор не снимает', async () => {
    const onSelect = vi.fn();
    mount({ onSelectConstruction: onSelect, selectedIds: new Set(['w1']), planBusy: true });
    await button('стена');
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('рядом с планом Esc при черновике обмера выбор не снимает, следующий - снимает', async () => {
    const onSelect = vi.fn();
    let draft = true;
    const measureDraft = () => draft;
    mount({ onSelectConstruction: onSelect, selectedIds: new Set(['w1']), measureDraft });
    await button('стена');
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(onSelect).not.toHaveBeenCalled();
    draft = false;
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(onSelect).toHaveBeenCalledWith(null);
  });

  it('клик по стене - выбор {id}, без локальной подсветки; в пустоту - сброс', async () => {
    const onSelect = vi.fn();
    mount({ onSelectConstruction: onSelect, selectedIds: new Set(['w1']) });
    fireEvent.click(await button('стена'));
    expect(onSelect).toHaveBeenLastCalledWith('w1');
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-local', '');
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-ids', 'w1');
    fireEvent.click(screen.getByRole('button', { name: 'пустота' }));
    expect(onSelect).toHaveBeenLastCalledWith(null);
  });

  it('повторный клик по выбранной стене снимает выбор, и после движения камеры тоже', async () => {
    const onSelect = vi.fn();
    const view = mount({ onSelectConstruction: onSelect });
    fireEvent.click(await button('стена'));
    expect(onSelect).toHaveBeenLastCalledWith('w1');
    // Родитель применил общий выбор.
    view.rerender(
      <QueryClientProvider client={new QueryClient()}>
        <CadFloor3dView
          params={params}
          onSelectConstruction={onSelect}
          selectedIds={new Set(['w1'])}
        />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'камера' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'стена' }));
    expect(onSelect).toHaveBeenLastCalledWith(null);
    expect(onSelect).toHaveBeenCalledTimes(2);
  });

  it('стена, выбранная в плане: первый клик в 3D открывает плашку, а не снимает выбор', async () => {
    const onSelect = vi.fn();
    mount({ onSelectConstruction: onSelect, selectedIds: new Set(['w1']) });
    fireEvent.click(await button('стена'));
    expect(onSelect).toHaveBeenLastCalledWith('w1');
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
  });

  it('без общего выбора (страница объекта) стена подсвечивается локально, повторный клик снимает', async () => {
    mount({ readOnly: true });
    fireEvent.click(await button('стена'));
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-local', 'w1');
    fireEvent.click(screen.getByRole('button', { name: 'камера' }));
    fireEvent.click(screen.getByRole('button', { name: 'стена' }));
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-local', '');
  });

  it('Esc и закрытие плашки очищают общий выбор', async () => {
    const onSelect = vi.fn();
    mount({ onSelectConstruction: onSelect, selectedIds: new Set(['w1']) });
    fireEvent.click(await button('стена'));
    onSelect.mockClear();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onSelect).toHaveBeenCalledWith(null);
    onSelect.mockClear();
    fireEvent.click(screen.getByRole('button', { name: 'стена' }));
    onSelect.mockClear();
    fireEvent.click(screen.getByRole('button', { name: 'Закрыть карточку' }));
    expect(onSelect).toHaveBeenCalledWith(null);
  });

  it('клик по перегородке - выбор {id} как у стены, плашка с отметками без объёма', async () => {
    const wall = floor3dFixture().walls[0]!;
    vi.mocked(client.readCadFloor3D).mockImplementation(
      () =>
        ok(
          floor3dFixture({
            walls: [
              {
                ...wall,
                construction_key: 'w3',
                kind: 'frame_partition',
                family: 'frame_partition',
              },
            ],
          }),
        ) as never,
    );
    const partition = construction({ id: 'w3', kind: 'frame_partition' });
    vi.mocked(client.readCadConstructions).mockImplementation(
      () =>
        ok({
          ...constructionsRead(),
          constructions: [
            {
              ...partition,
              computed: { ...partition.computed, wall_area_m2: 13.5, volume_m3: null },
            },
          ],
        }) as never,
    );
    const onSelect = vi.fn();
    mount({ onSelectConstruction: onSelect, selectedIds: new Set(['w3']), panelCardId: 'w3' });
    fireEvent.click(await button('перегородка'));
    expect(onSelect).toHaveBeenLastCalledWith('w3');
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-local', '');
    const dialog = await screen.findByRole('dialog', { name: 'Каркасная перегородка ГКЛ' });
    // Площадь - в карточке правой панели, у курсора остаются отметки.
    await vi.waitFor(() => expect(dialog).not.toHaveTextContent('13,5 м²'));
    expect(dialog).toHaveTextContent('Низ, м');
    expect(dialog).not.toHaveTextContent('Объём');
  });

  it('перемычка: «Выбрать стену» выбирает владельца и переключает плашку на него', async () => {
    const lintel = floor3dFixture().lintels[0]!;
    vi.mocked(client.readCadFloor3D).mockImplementation(
      () => ok(floor3dFixture({ lintels: [{ ...lintel, host_id: 'w1' }] })) as never,
    );
    vi.mocked(client.readCadConstructions).mockImplementation(
      () => ok({ ...constructionsRead(), constructions: [construction({ id: 'w1' })] }) as never,
    );
    const onSelect = vi.fn();
    mount({ onSelectConstruction: onSelect, selectedIds: new Set(['w1']) });
    fireEvent.click(await button('перемычка'));
    const lintelDialog = await screen.findByRole('dialog', { name: 'Перемычка над дверью' });
    await vi.waitFor(() => expect(lintelDialog).toHaveTextContent('Стена: Кладка, 120 мм'));
    expect(onSelect).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Выбрать стену' }));
    expect(onSelect).toHaveBeenCalledWith('w1');
    expect(await screen.findByRole('dialog', { name: 'Кладка' })).toBeInTheDocument();
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-local', '');
  });

  it('перемычка выделяется только локально: общий выбор не меняется', async () => {
    const onSelect = vi.fn();
    mount({ onSelectConstruction: onSelect, selectedIds: new Set(['w1']) });
    fireEvent.click(await button('перемычка'));
    expect(onSelect).not.toHaveBeenCalled();
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-local', 'o1');
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-ids', 'w1');
  });

  it('закрытие плашки перемычки и повторный щелчок по ней выбор стены не снимают', async () => {
    const onSelect = vi.fn();
    mount({ onSelectConstruction: onSelect, selectedIds: new Set(['w1']) });
    fireEvent.click(await button('перемычка'));
    const dialog = await screen.findByRole('dialog', { name: 'Перемычка над дверью' });
    fireEvent.click(within(dialog).getByRole('button', { name: /Закрыть/ }));
    expect(screen.queryByRole('dialog')).toBeNull();
    fireEvent.click(await button('перемычка'));
    fireEvent.click(await button('перемычка'));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('скрытые категории и общий выбор доходят до холста', async () => {
    mount({ selectedIds: new Set(['w1', 'slab']), hiddenCategories: new Set(['masonry']) });
    const canvas = await screen.findByTestId('canvas', {}, { timeout: 5000 });
    expect(canvas).toHaveAttribute('data-ids', 'w1,slab');
    expect(canvas).toHaveAttribute('data-hidden', 'masonry');
  });
});

describe('3D-вид: страж несохранённых параметров', () => {
  it('отложенный выбор не меняет в 3D ничего; Esc не доходит до открытого вопроса', async () => {
    const onSelect = vi.fn();
    const deferred: (() => void)[] = [];
    const guard = vi.fn((_next: string | null, action: () => void) => {
      deferred.push(action);
      return false;
    });
    const later = vi.fn();
    mount({ onSelectConstruction: onSelect, selectedIds: new Set(['w1']), guardSelection: guard });
    fireEvent.click(await button('плита'));
    expect(guard).toHaveBeenLastCalledWith('slab', expect.any(Function));
    fireEvent.click(await button('пустота'));
    expect(guard).toHaveBeenLastCalledWith(null, expect.any(Function));
    document.addEventListener('keydown', later);
    fireEvent.keyDown(document.body, { key: 'Escape' });
    document.removeEventListener('keydown', later);
    expect(later).not.toHaveBeenCalled();
    expect(onSelect).not.toHaveBeenCalled();
    expect(screen.queryByRole('dialog')).toBeNull();
    // Ответ «Не сохранять»: отложенное действие выполняется целиком.
    act(() => deferred[0]?.());
    expect(onSelect).toHaveBeenCalledWith('slab');
  });
});
