import type { CadBuilding3dDoorRead, CadBuilding3dWindowRead } from '@quantor/api-client';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { IArFloor } from '@/lib/cad/building-kinds';

import {
  arSummaryRows,
  BuildingFloorPanel,
  shaftWarning,
  windowsSummary,
} from './BuildingFloorPanel';

const window = (accepted: boolean): CadBuilding3dWindowRead => ({
  opening_id: `o-${accepted ? 'a' : 'c'}`,
  shell: [
    [0, 0],
    [1000, 0],
    [1000, 200],
  ],
  sill_z_bottom_mm: 0,
  glass_z_bottom_mm: 900,
  glass_z_top_mm: 2400,
  lintel_z_top_mm: 2800,
  accepted,
  source: 'facade',
});

describe('строка «Окна» панели этажа', () => {
  it('принятые и кандидаты считаются отдельно', () => {
    expect(windowsSummary([window(true), window(true), window(false)])).toBe(
      'принятые 2, кандидаты 1',
    );
  });

  it('окон нет - нули, не «—»', () => {
    expect(windowsSummary([])).toBe('принятые 0, кандидаты 0');
  });

  it('окна не запрошены - «—», не ноль', () => {
    expect(windowsSummary(null)).toBe('—');
    expect(windowsSummary(undefined)).toBe('—');
  });
});

describe('элементы АР в карточке этажа', () => {
  const shell = window(true).shell;
  // Копия типового листа: карточка не запрашивает объёмы и рисуется без провайдеров.
  const plain: IArFloor = {
    job_id: 'j1',
    revision_id: 'r1',
    document_id: 'd1',
    page_index: 0,
    view: 0,
    label: '2 этаж',
    typical_of: '2, 3 эт.',
    elevation_known: true,
    base_z_mm: 3000,
    floor_z_mm: 3000,
    floor_height_mm: 3000,
    floor_height_known: true,
    slab_thickness_mm: 200,
    slab_thickness_known: true,
    outline: shell,
    outline_source: 'slab',
    bbox: null,
    corps: null,
    section: null,
    group_key: 'k1',
    group_label: 'К1',
    offset_mm: [0, 0],
    alignment: 'reference',
    alignment_axes: [],
    alignment_message: null,
  };
  const door = (patch: Partial<CadBuilding3dDoorRead> = {}): CadBuilding3dDoorRead => ({
    opening_id: 'd',
    shell,
    opening_height_mm: 2100,
    width_mm: 900,
    z_bottom_mm: 3000,
    z_top_mm: 5100,
    resolution_source: 'rule_derived',
    ...patch,
  });
  const show = (floor: IArFloor) =>
    render(
      <BuildingFloorPanel
        floor={floor}
        state={null}
        groupSheetCount={1}
        view={{ params: null, pending: false }}
        detail={false}
        onOpenDetail={() => undefined}
        onOpenSheet={() => undefined}
      />,
    );

  it('этаж без АР - ни строк, ни предупреждения', () => {
    expect(arSummaryRows(plain)).toEqual([]);
    expect(arSummaryRows({ ...plain, doors: [], lintels: [], stairs: [] })).toEqual([]);
    expect(shaftWarning(plain)).toBeNull();
    show(plain);
    expect(screen.queryByText('Двери')).toBeNull();
    expect(screen.queryByText(/Шахт лифтов/)).toBeNull();
  });

  it('количества, допущения, причины пропуска и разрывы шахты', () => {
    show({
      ...plain,
      doors: [
        door(),
        door({ resolution_source: 'skill_assumption' }),
        door({ kind: 'lift_door' }),
        door({ excluded_reason: 'height_missing' }),
        door({ excluded_reason: 'height_missing' }),
        door({ excluded_reason: 'marker_row' }),
      ],
      lift_shafts: [
        {
          shaft_id: 's',
          zone_shell: shell,
          z_top_mm: 6000,
          missing_slab_openings: ['k1:z3000', 'k1:gap:z3000..z9000'],
        },
        { shaft_id: 'ok', zone_shell: shell, z_top_mm: 6000, missing_slab_openings: [] },
      ],
    });
    expect(screen.getByText('Двери').nextSibling).toHaveTextContent('2, по допущению 1');
    expect(screen.getByText('Двери лифтов').nextSibling).toHaveTextContent('1');
    expect(screen.getByText('Шахты лифтов').nextSibling).toHaveTextContent('2');
    expect(screen.getByText('Двери не показаны').nextSibling).toHaveTextContent(
      'нет высоты 2, маячный ряд 1',
    );
    expect(screen.queryByText('Перемычки')).toBeNull();
    expect(screen.getByText(/Шахт лифтов с разрывами: 1/)).toHaveTextContent('по высоте: 2.');
  });
});
