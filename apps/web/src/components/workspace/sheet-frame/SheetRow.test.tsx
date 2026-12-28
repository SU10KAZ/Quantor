import { fireEvent, render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { SHEET_STATUS } from '@/lib/sheet-status';

import { sheetPlace, sheetTooltip, type ISheetHeading } from './sheet-heading';
import { sheetNameOf } from './sheet-names';
import { REMARK_HINT, SheetRow } from './SheetRow';
import { SheetSourceSwitch, SheetViewSwitch } from './SheetViewSwitch';

const HEADING: ISheetHeading = {
  title: 'План 16 этажа',
  place: '+45,000 · АР1.1, лист 18',
  tooltip: 'Корпус 9, 16 этаж\nАР1.1\nверсия файла 2',
  status: SHEET_STATUS.review,
  busy: false,
  detail: 'Нужно: принять лист',
  oldRun: false,
};

const mount = (patch: Partial<ComponentProps<typeof SheetRow>> = {}) =>
  render(
    <SheetRow
      heading={HEADING}
      views={null}
      switcher={null}
      remark={null}
      menu={null}
      decision={null}
      {...patch}
    />,
  );

const button = (name: string) => screen.getByRole('button', { name });

describe('строка листа', () => {
  it('название, место и одно слово состояния; файл и версия - в подсказке', () => {
    mount();
    expect(screen.getByRole('heading', { level: 1, name: 'План 16 этажа' })).toBeInTheDocument();
    expect(screen.getByText('+45,000 · АР1.1, лист 18')).toBeInTheDocument();
    expect(screen.getAllByText('Проверить')).toHaveLength(1);
    // Состояние различимо не только цветом: рядом со словом - значок.
    expect(document.querySelectorAll('[data-mark="dot"]')).toHaveLength(1);
    expect(screen.getByTitle(/версия файла 2/)).toBeInTheDocument();
    expect(screen.queryByText(/версия файла/)).toBeNull();
  });

  it('состояние не прочитано - его нет; на экране не последний расчёт - пометка', () => {
    const { unmount } = mount({ heading: { ...HEADING, status: null, oldRun: true } });
    expect(screen.queryByText('Прежний расчёт')).toBeNull();
    unmount();
    mount({ heading: { ...HEADING, oldRun: true } });
    expect(screen.getByText('Прежний расчёт')).toBeInTheDocument();
  });

  it('несколько видов: переключатель вида; один - его нет', () => {
    const onChange = vi.fn();
    const { unmount } = mount({ views: { items: [1, 2, 3], value: 2, onChange } });
    fireEvent.click(button('Вид 3'));
    expect(onChange).toHaveBeenCalledWith(3);
    unmount();
    mount();
    expect(screen.queryByRole('group', { name: 'Вид листа' })).toBeNull();
  });

  it('«Замечание»: идёт отметка - та же кнопка её отменяет; нельзя - причина в подсказке', () => {
    const onClick = vi.fn();
    const { unmount } = mount({ remark: { marking: false, blocked: null, onClick } });
    expect(button('Замечание')).toHaveAttribute('title', REMARK_HINT);
    fireEvent.click(button('Замечание'));
    expect(onClick).toHaveBeenCalledTimes(1);
    unmount();
    const marking = mount({ remark: { marking: true, blocked: null, onClick } });
    expect(button('Отменить отметку')).toHaveAttribute('aria-pressed', 'true');
    marking.unmount();
    mount({ remark: { marking: false, blocked: 'Лист строится', onClick } });
    expect(button('Замечание')).toBeDisabled();
    expect(button('Замечание')).toHaveAttribute('title', 'Лист строится');
  });
});

describe('место листа', () => {
  const name = (title: string | null) => sheetNameOf({ index: 17, label: '18', title });

  it.each([
    ['План 16 этажа на отм. +45.000', 'АР1.1', '+45,000 · АР1.1, лист 18'],
    ['План 16 этажа', 'АР1.1', 'АР1.1, лист 18'],
    ['План 16 этажа', null, '2401-К7, лист 18'],
    // Заголовок сам говорит номер листа: второй раз его не пишем.
    [null, 'АР1.1', 'АР1.1'],
  ])('%s, %s', (title, code, text) => {
    expect(sheetPlace({ name: name(title), sheet: '18', code, documentTitle: '2401-К7.pdf' })).toBe(
      text,
    );
  });

  it('подсказка: полное имя, файл без «.pdf», версия', () => {
    expect(
      sheetTooltip({ name: name('План кровли'), documentTitle: '2401.pdf', revision: '2' }),
    ).toBe('План кровли\n2401\nверсия файла 2');
  });
});

describe('План, Рядом, 3D', () => {
  it.each([
    ['План', 'plan'],
    ['Рядом', 'split'],
    ['3D', '3d'],
  ] as const)('«%s» отдаёт вид и отмечен, когда выбран', (label, mode) => {
    const onModeChange = vi.fn();
    const { unmount } = render(
      <SheetViewSwitch floor3d={{ mode: mode === 'plan' ? '3d' : 'plan', onModeChange }} />,
    );
    fireEvent.click(button(label));
    expect(onModeChange).toHaveBeenCalledWith(mode);
    unmount();
    render(<SheetViewSwitch floor3d={{ mode, onModeChange }} />);
    expect(button(label)).toHaveAttribute('aria-pressed', 'true');
  });

  it('источник 3D: контуры листа или этаж с высотами; на плане его нет', () => {
    const onSourceChange = vi.fn();
    const floor3d = { onModeChange: vi.fn(), source: 'masks' as const, onSourceChange };
    const { rerender } = render(<SheetSourceSwitch floor3d={{ ...floor3d, mode: 'split' }} />);
    expect(button('Контуры')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(button('Этаж с высотами'));
    expect(onSourceChange).toHaveBeenCalledWith('dxf');
    rerender(<SheetSourceSwitch floor3d={{ ...floor3d, mode: 'plan' }} />);
    expect(screen.queryByRole('group', { name: 'Источник 3D' })).toBeNull();
  });
});
