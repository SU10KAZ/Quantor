import { fireEvent, render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { drawingScaleOf } from './drawing-scale';
import { SheetStrip } from './SheetStrip';

type Props = ComponentProps<typeof SheetStrip>;

const measuring = (patch: Partial<NonNullable<Props['measuring']>> = {}) => ({
  on: false,
  blocked: null,
  label: 'Измерить',
  onStart: vi.fn(),
  onDone: vi.fn(),
  tools: <button type="button">Линия</button>,
  ...patch,
});
const edit = (patch: Partial<NonNullable<Props['edit']>> = {}) => ({
  editing: false,
  block: null,
  asking: false,
  unsaved: [],
  onToggle: vi.fn(),
  onStay: vi.fn(),
  onDiscard: vi.fn(),
  ...patch,
});

const mount = (patch: Partial<Props> = {}) => {
  const props: Props = {
    zoomPercent: 65,
    onZoomOut: vi.fn(),
    onZoomIn: vi.fn(),
    onFit: vi.fn(),
    onPanEnd: null,
    planHidden: false,
    measuring: measuring(),
    edit: edit(),
    onShowPanel: null,
    scale: { text: '1:100', source: 'по размерам' },
    calibrating: { on: false, blocked: null, onToggle: vi.fn() },
    ...patch,
  };
  return { props, ...render(<SheetStrip {...props} />) };
};

const button = (name: string | RegExp) => screen.getByRole('button', { name });
const names = () => screen.getAllByRole('button').map((item) => item.textContent?.trim());

describe('полоса под чертежом', () => {
  it('масштаб вида, «Весь лист», «Измерить», «Исправить» - каждая кнопка своё', () => {
    const { props } = mount();
    expect(screen.getByLabelText('Масштаб вида')).toHaveTextContent('65 %');
    for (const [name, action] of [
      ['Уменьшить', props.onZoomOut],
      ['Увеличить', props.onZoomIn],
      ['Весь лист', props.onFit],
      ['Измерить', props.measuring?.onStart],
      ['Исправить', props.edit?.onToggle],
    ] as const) {
      fireEvent.click(button(name));
      expect(action).toHaveBeenCalledTimes(1);
    }
  });

  it('идёт обмер: вместо «Измерить» и «Исправить» - инструменты и «Готово»', () => {
    const { props } = mount({ measuring: measuring({ on: true }) });
    expect(button('Линия')).toBeInTheDocument();
    expect(names()).not.toContain('Измерить');
    expect(names()).not.toContain('Исправить');
    fireEvent.click(button('Готово'));
    expect(props.measuring?.onDone).toHaveBeenCalledTimes(1);
  });

  it('идёт правка: обмера нет, «Готово» одно', () => {
    mount({ edit: edit({ editing: true }) });
    expect(names()).not.toContain('Измерить');
    expect(screen.getAllByRole('button', { name: 'Готово' })).toHaveLength(1);
  });

  it('обмер закрыт: причина в подсказке', () => {
    mount({ measuring: measuring({ blocked: 'Обмер закрыт' }) });
    expect(button('Измерить')).toBeDisabled();
    expect(button('Измерить')).toHaveAttribute('title', 'Обмер закрыт');
  });

  it('панорама видна, только пока включена, и выключается отсюда', () => {
    const onPanEnd = vi.fn();
    const { unmount } = mount();
    expect(screen.queryByRole('button', { name: 'Панорама' })).toBeNull();
    unmount();
    mount({ onPanEnd });
    fireEvent.click(button('Панорама'));
    expect(onPanEnd).toHaveBeenCalledTimes(1);
  });

  it('план закрыт 3D: остаётся только правка, без неё полосы нет', () => {
    const { unmount } = mount({ planHidden: true });
    expect(names()).toEqual(['Исправить']);
    unmount();
    const { container } = mount({ planHidden: true, edit: null });
    expect(container).toBeEmptyDOMElement();
  });

  it('телефон: только «Весь лист», калибровки нет', () => {
    const { props } = mount({ phone: true, edit: null, calibrating: null });
    expect(screen.getAllByRole('button')).toEqual([button('Весь лист')]);
    fireEvent.click(button('Весь лист'));
    expect(props.onFit).toHaveBeenCalledTimes(1);
  });

  it('масштаб чертежа - мелкой подписью, нажатие включает калибровку', () => {
    const { props } = mount();
    expect(screen.getByTestId('drawing-scale')).toHaveTextContent(/^1:100$/);
    fireEvent.click(button('Масштаб. Масштаб чертежа 1:100, по размерам'));
    expect(props.calibrating?.onToggle).toHaveBeenCalledTimes(1);
  });

  it('калибровать нельзя - подпись без кнопки; масштаба нет - так и сказано', () => {
    mount({ calibrating: null, scale: { text: null, source: null } });
    expect(screen.getByTestId('drawing-scale').tagName).toBe('SPAN');
    expect(screen.getByTestId('drawing-scale')).toHaveTextContent('масштаб не задан');
  });

  it('идёт калибровка: что сделать и отмена', () => {
    const onToggle = vi.fn();
    mount({ calibrating: { on: true, blocked: null, onToggle } });
    expect(screen.getByRole('status')).toHaveTextContent('Щёлкните две точки');
    fireEvent.click(button('Отмена'));
    expect(onToggle).toHaveBeenCalledTimes(1);
  });
});

describe('масштаб чертежа', () => {
  it('калибровка человека главнее масштаба расчёта; нет ни того, ни другого - пусто', () => {
    const cad = {
      source: null,
      passed: true,
      hold_reasons: [],
      mm_per_pt: 35.2778,
    } as unknown as Parameters<typeof drawingScaleOf>[1];
    expect(drawingScaleOf('35.27777778', cad)).toEqual({
      text: '1:100',
      source: 'калибровка листа',
    });
    expect(drawingScaleOf(null, null)).toEqual({ text: null, source: null });
  });
});
