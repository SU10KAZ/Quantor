import type { CadMonolithSheetMasksRead, CadMonolithSheetRead } from '@quantor/api-client';
import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { CadMonolithSheetSpec } from './CadMonolithSheetSpec';

const makeSheet = (patch: Partial<CadMonolithSheetRead> = {}): CadMonolithSheetRead => ({
  id: 'ms1',
  revision_id: 'r1',
  page_index: 5,
  title: 'План перекрытия на отм. +6.600',
  sheet_kind: 'horizontal',
  elevation_m: 6.6,
  building_keys: ['К1', 'К2'],
  extraction_mode: 'vector',
  mask_status: 'approved',
  has_masks: true,
  counts: {
    column: 4,
    slab: 2,
    foundation: 1,
    slab_hole: 3,
    wall: 5,
    core: 1,
    pillar: 2,
    ramp: 1,
    zero_class: 0,
  },
  areas_m2: {
    slab: 1234.56,
    column: 1.44,
    zero_class: 0,
  },
  qa_notes: ['Проверить проём у оси Б'],
  updated_at: '2026-12-07T00:00:00Z',
  ...patch,
});

const makeMasks = (patch: Partial<CadMonolithSheetMasksRead> = {}): CadMonolithSheetMasksRead => ({
  revision_id: 'r1',
  page_index: 5,
  sheet_kind: 'horizontal',
  mask_status: 'approved',
  page_size_pt: [842, 595],
  rotation: 0,
  window_pt: null,
  elements: [
    {
      id: 'el-col-1',
      element_class: 'column',
      area_m2: 0.36,
      details: { mark: 'Км-1', width_mm: 600, length_mm: 600, height_mm: 3000 },
      polygons_pt: [],
    },
    {
      id: 'el-slab-1',
      element_class: 'slab',
      area_m2: 617.28,
      details: { name: 'Плита Пм-1', thickness_mm: 200 },
      polygons_pt: [],
    },
    {
      id: 'el-col-2',
      element_class: 'column',
      area_m2: null,
      details: { diameter_mm: 500, section_mm: 'Ø500' },
      polygons_pt: [],
    },
  ],
  ...patch,
});

describe('CadMonolithSheetSpec', () => {
  it('отображает шапку и сводную таблицу, замечания остаются в проверке', () => {
    render(<CadMonolithSheetSpec sheet={makeSheet()} />);

    // Состояние листа написано над чертежом, во второй раз его здесь нет.
    expect(screen.queryByText('Принят')).toBeNull();
    expect(screen.getByText('План перекрытия на отм. +6.600')).toBeInTheDocument();
    expect(
      screen.getByText(
        'Перекрытия · отм. +6.600 · К1, К2 · масштаб листа не подтверждён · режим: вектор',
      ),
    ).toBeInTheDocument();

    const table = screen.getByRole('table', { name: 'Спецификация контуров' });
    const rows = within(table).getAllByRole('row');
    // 1 заголовок + 8 ненулевых классов + 1 итог
    expect(rows).toHaveLength(10);

    const rowLabels = rows.slice(1).map((row) => within(row).getAllByRole('cell')[0]?.textContent);
    expect(rowLabels).toEqual([
      'Фундамент',
      'Плиты',
      'Проёмы в плите',
      'Стены',
      'Ядра',
      'Колонны',
      'Пилоны',
      'ramp',
      'Всего контуров',
    ]);

    // Плиты: 2 шт., 1 234,56 м²
    const slabCells = within(rows[2]!).getAllByRole('cell');
    expect(slabCells[1]).toHaveTextContent('2');
    expect(slabCells[2]?.textContent?.replace(/\u00a0/g, ' ')).toBe('1 234,56');

    // Итоговая строка: сумма количеств = 1+2+3+5+1+4+2+1 = 19, площадь не суммируется ('—')
    const totalCells = within(rows[9]!).getAllByRole('cell');
    expect(totalCells[0]).toHaveTextContent('Всего контуров');
    expect(totalCells[1]).toHaveTextContent('19');
    expect(totalCells[2]).toHaveTextContent('—');

    expect(screen.queryByText(/Проверить проём у оси Б/)).toBeNull();
  });

  it('показывает площадь в итоге, если она задана ровно у одного класса', () => {
    render(
      <CadMonolithSheetSpec
        sheet={makeSheet({
          mask_status: 'needs_review',
          elevation_m: -3.3,
          extraction_mode: 'revit_raster_tiles',
          building_keys: [],
          title: null,
          qa_notes: [],
          counts: { slab: 1, slab_hole: 2 },
          areas_m2: { slab: 510.25 },
        })}
      />,
    );

    expect(screen.queryByText('Проверить')).toBeNull();
    expect(
      screen.getByText(
        'Перекрытия · отм. -3.300 · масштаб листа не подтверждён · режим: растр-тайлы',
      ),
    ).toBeInTheDocument();

    const table = screen.getByRole('table', { name: 'Спецификация контуров' });
    const rows = within(table).getAllByRole('row');
    const totalCells = within(rows.at(-1)!).getAllByRole('cell');
    expect(totalCells[1]).toHaveTextContent('3');
    expect(totalCells[2]?.textContent?.replace(/\u00a0/g, ' ')).toBe('510,25');
  });

  it('строит сводную таблицу из masks.elements, если counts и areas_m2 пустые', () => {
    render(
      <CadMonolithSheetSpec
        sheet={makeSheet({ counts: {}, areas_m2: {}, qa_notes: [] })}
        masks={makeMasks()}
      />,
    );

    const table = screen.getByRole('table', { name: 'Спецификация контуров' });
    const rows = within(table).getAllByRole('row');
    const rowLabels = rows.slice(1).map((row) => within(row).getAllByRole('cell')[0]?.textContent);
    expect(rowLabels).toEqual(['Плиты', 'Колонны', 'Всего контуров']);

    const totalCells = within(rows.at(-1)!).getAllByRole('cell');
    expect(totalCells[1]).toHaveTextContent('3');
    expect(totalCells[2]).toHaveTextContent('—');
  });

  it('отображает раскрываемую поэлементную расшифровку с параметрами details и статусами загрузки', () => {
    const { rerender } = render(<CadMonolithSheetSpec sheet={makeSheet()} masks={makeMasks()} />);

    const summary = screen.getByText('Поэлементно (3)');
    const details = summary.closest('details');
    expect(details).not.toBeNull();
    expect(details).not.toHaveAttribute('open');

    expect(screen.getByText('Плита Пм-1')).toBeInTheDocument();
    expect(screen.getByText(/t = 200 мм/)).toBeInTheDocument();
    expect(screen.getByText('Км-1')).toBeInTheDocument();
    expect(screen.getByText(/600×600 мм, h = 3/)).toBeInTheDocument();
    expect(screen.getByText('el-col-2')).toBeInTheDocument();
    expect(screen.getByText(/Ø 500 мм, Ø500 мм/)).toBeInTheDocument();

    rerender(<CadMonolithSheetSpec sheet={makeSheet()} masks={null} masksLoading />);
    expect(screen.getByRole('status')).toHaveTextContent('Загрузка поэлементного списка…');

    rerender(
      <CadMonolithSheetSpec sheet={makeSheet()} masks={null} masksError="Сервер недоступен" />,
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Сервер недоступен');
  });

  it('вместо осей схемы-ключа называет оси листа', () => {
    const masks = makeMasks({
      scale_confirmed: true,
      mm_per_pt: 35.2778,
      axes: { x_pt: { '5/1': 10, '5/2': 20 }, y_pt: { '5/А': 10 } },
      region_grids: [
        {
          roi: 1,
          building: null,
          axes: { x_pt: { '3': 10, '4': 20, '5': 30 }, y_pt: { Е: 10, Ж: 20 } },
          warnings: ['Без подтверждения линией: 3, 4, 5'],
        },
      ],
    });
    const { rerender } = render(<CadMonolithSheetSpec sheet={makeSheet()} masks={masks} />);
    expect(screen.getByText('Оси листа').closest('p')).toHaveTextContent(
      'Оси листа — X: 2, Y: 1 · 35,2778 мм/пт PDF',
    );
    expect(screen.queryByText('Оси по видам')).toBeNull();
    expect(screen.queryByText(/Без подтверждения линией/)).toBeNull();

    // Масштаб листа не подтверждён — показывается то, что прочитано в виде.
    rerender(
      <CadMonolithSheetSpec sheet={makeSheet()} masks={{ ...masks, scale_confirmed: false }} />,
    );
    expect(screen.getByText('Оси по видам').closest('section')).toHaveTextContent('X: 3, Y: 2');
    expect(screen.queryByText('Оси листа')).toBeNull();
  });
});
