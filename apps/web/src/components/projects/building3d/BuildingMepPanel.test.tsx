import type { TenderBuildingLayerRead } from '@quantor/api-client';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { BuildingMepPanel } from './BuildingMepPanel';
import type { IBuildingCalcRow } from './useBuildingCalc';

const row = (
  id: string,
  discipline: TenderBuildingLayerRead['discipline'],
  system: TenderBuildingLayerRead['system'],
  selected: boolean,
): IBuildingCalcRow => ({
  layer: {
    calc_id: id,
    version_id: `v-${id}`,
    discipline,
    system,
    title: `Расчёт ${id}`,
    number: 1,
    label: 'v1',
    view_keys: [],
  },
  floors: 2,
  selected,
  loaded: 2,
  failed: 0,
});

const ROWS = [
  row('vent', 'mech', 'ventilation', false),
  row('fire', 'ss', 'ss_fire_alarm', true),
  row('p1', 'eom', 'power', true),
  row('p2', 'eom', 'power', false),
];

const mount = (rows = ROWS) => {
  const onToggle = vi.fn();
  const onWalls = vi.fn();
  render(<BuildingMepPanel rows={rows} onToggle={onToggle} wallsShown={false} onWalls={onWalls} />);
  fireEvent.click(screen.getByRole('button', { name: /Что показать/ }));
  return { onToggle, onWalls };
};

afterEach(cleanup);

describe('Панель «ВИС (ЭОМ СС)»', () => {
  it('разделы по порядку: ЭОМ, СС, остальные системы, архитектура', () => {
    mount();
    expect(screen.getAllByRole('region').map((item) => item.getAttribute('aria-label'))).toEqual([
      'ЭОМ',
      'СС',
      'Остальные системы',
      'Архитектура',
    ]);
    const rest = within(screen.getByRole('region', { name: 'Остальные системы' }));
    expect(rest.getByRole('checkbox', { name: 'Вентиляция' })).not.toBeChecked();
  });

  it('система включена частично: щелчок включает все её расчёты', () => {
    const { onToggle } = mount();
    const power = screen.getByRole('checkbox', { name: 'Силовое электрооборудование' });
    expect(power).toHaveProperty('indeterminate', true);
    fireEvent.click(power);
    expect(onToggle.mock.calls).toEqual([
      ['p1', true],
      ['p2', true],
    ]);
  });

  it('раздел включён целиком: щелчок выключает его', () => {
    const { onToggle } = mount();
    fireEvent.click(screen.getByRole('checkbox', { name: 'СС' }));
    expect(onToggle.mock.calls).toEqual([['fire', false]]);
  });

  it('стены включаются галочкой', () => {
    const { onWalls } = mount();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Архитектура: стены' }));
    expect(onWalls).toHaveBeenCalledWith(true);
  });

  it('отдельный расчёт переключается в раскрытой системе', () => {
    const { onToggle } = mount();
    fireEvent.click(
      screen.getByRole('button', { name: 'Показать расчёты: Силовое электрооборудование' }),
    );
    fireEvent.click(screen.getByRole('checkbox', { name: 'Расчёт p2' }));
    expect(onToggle.mock.calls).toEqual([['p2', true]]);
  });
});
