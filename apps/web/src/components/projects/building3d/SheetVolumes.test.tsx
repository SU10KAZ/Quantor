import type { CadSheetVolumesRead } from '@quantor/api-client';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';

import { SheetVolumes } from './SheetVolumes';

const draft = {
  generator_version: 'cad_monolith.test',
  masks_sha256: 'abcdef0123456789',
  accepted: false,
} as const;
const data: CadSheetVolumesRead = {
  ...draft,
  hold: null,
  sheets: [
    {
      page: 16,
      view: '16',
      title: 'Схема 6-7 этажей',
      floors: [6, 7],
      tops_mm: [25400, 29000],
      note: 'Отметка плиты расходится с заголовком листа',
      volumes_m3: { slab: 280 },
      total_m3: 280,
      gaps: 1,
    },
    {
      page: 12,
      view: '12.2',
      title: null,
      floors: [],
      tops_mm: [],
      note: null,
      volumes_m3: {},
      total_m3: null,
      gaps: 1,
    },
  ],
  rows: [
    {
      ...draft,
      page: 16,
      view: '16',
      kind: 'slab',
      elements: ['s1'],
      area_m2: 700,
      size_mm: 200,
      base_mm: null,
      plates: 2,
      volume_m3: 280,
      basis: 'подпись внутри плиты',
      label_pt: null,
      above: null,
      repeated_m2: null,
      repeated_sheet: null,
    },
  ],
  not_counted: [
    {
      page: 12,
      view: '12.2',
      kind: 'slab',
      elements: ['s1'],
      reason: 'Внутри контура нет подписи толщины',
      area_m2: 1790.6,
      candidate_mm: 300,
      candidate_m3: 537.2,
    },
    {
      page: 16,
      view: '16',
      kind: 'upright',
      elements: ['v1', 'v2'],
      reason: 'Над вертикалью нет плиты на листах тома',
      area_m2: null,
      candidate_mm: null,
      candidate_m3: null,
    },
  ],
  unmasked_pages: [],
  other_pages: [],
  volumes_m3: { slab: 280 },
  total_m3: 280,
};

it('показывает черновик по листам и отделяет непосчитанное от суммы', async () => {
  const onOpen = vi.fn();
  render(<SheetVolumes data={data} onOpen={onOpen} />);
  expect(screen.getByText(/Монолит по листам: 280,0 м³/)).toHaveTextContent(
    'по контурам КР, черновик, не проверено человеком',
  );
  expect(screen.getByText(/С монолитом по АР не складывайте/)).toBeInTheDocument();
  const table = within(screen.getAllByRole('table')[0]!);
  const [, pack, bare, total] = table.getAllByRole('row');
  expect(pack).toHaveTextContent('166–7280,01280,0————225,400; 29,000');
  // Нет основания — прочерк, а не ноль.
  expect(bare).toHaveTextContent('12.2——1———————');
  expect(total).toHaveTextContent('Том280,02280,0————');

  expect(screen.getByText(/Вид 16: Отметка плиты расходится/)).toBeInTheDocument();

  await userEvent.click(screen.getByText(/Не посчитано: 2/));
  const gap = screen.getByText(/Внутри контура нет подписи толщины/);
  expect(gap).toHaveTextContent('справочно 537,2 м³ при 300 мм, в сумму не входит');
  expect(screen.getByText(/Стены и колонны, 2 шт\./)).not.toHaveTextContent('справочно');
  await userEvent.click(within(gap.closest('li')!).getByText('12.2'));
  expect(onOpen).toHaveBeenCalledWith(12);
});

it('показывает этажи плиты с повтором отдельной строкой: сколько вычтено и с какого листа', async () => {
  const error = vi.spyOn(console, 'error').mockImplementation(() => {});
  const [whole] = data.rows;
  const cut = { ...whole!, area_m2: 600, plates: 1, volume_m3: 120 };
  render(
    <SheetVolumes
      data={{ ...data, rows: [whole!, { ...cut, repeated_m2: 100, repeated_sheet: '15' }] }}
      onOpen={vi.fn()}
    />,
  );
  await userEvent.click(screen.getByText('Строки расчёта: 2'));
  const rows = within(screen.getAllByRole('table')[1]!).getAllByRole('row');
  expect(rows[1]).not.toHaveTextContent('повтор');
  expect(rows[2]).toHaveTextContent('600,0');
  expect(rows[2]).toHaveTextContent('вычтен повтор 100,0 м² (лист 15)');
  // Две строки одной плиты — два ключа, иначе React теряет вторую.
  expect(error).not.toHaveBeenCalled();
  error.mockRestore();
});

it('называет планы без масок и листы без плана, чтобы сумма не выглядела полной', () => {
  const { rerender } = render(<SheetVolumes data={data} onOpen={vi.fn()} />);
  expect(screen.queryByText(/Листы без/)).toBeNull();
  rerender(
    <SheetVolumes
      data={{ ...data, unmasked_pages: [8, 21], other_pages: [3, 4] }}
      onOpen={vi.fn()}
    />,
  );
  expect(screen.getByText(/Листы без контуров/)).toHaveTextContent('Листы без контуров (2): 8, 21');
  expect(screen.getByText(/Листы без плана/)).toHaveTextContent(
    'Листы без плана (разрезы, узлы, общие данные): 3, 4',
  );
});

it('вместо нулей называет причину, когда маски построены прежним движком', () => {
  render(
    <SheetVolumes
      data={{ ...data, hold: 'Запустите разбор тома заново', sheets: [], rows: [], total_m3: null }}
      onOpen={vi.fn()}
    />,
  );
  expect(screen.getByText(/Объём по листам не посчитан/)).toHaveTextContent('разбор тома заново');
  expect(screen.queryByRole('table')).toBeNull();
});
