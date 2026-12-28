import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, describe, expect, it, vi } from 'vitest';

import { sourceBadge } from '@/lib/tender/sources';

import { SheetList, type ISheetListPage } from './SheetList';

/** Список листов: ярлыки «Распознан» и «CAD» независимы, без признака ярлыка нет. */

const page = (overrides: Partial<ISheetListPage> = {}): ISheetListPage => ({
  id: 'sheet-1',
  index: 0,
  label: null,
  regionCount: 0,
  cad: false,
  ...overrides,
});

beforeAll(() => {
  // jsdom не реализует scrollIntoView.
  Element.prototype.scrollIntoView = vi.fn();
});

describe('SheetList', () => {
  it('лист с регионами и CAD показывает оба ярлыка', () => {
    render(
      <SheetList
        pages={[page({ regionCount: 5, cad: true })]}
        activeIndex={0}
        onSelect={vi.fn()}
      />,
    );
    expect(screen.getByText('Распознан')).toBeInTheDocument();
    expect(screen.getByText('CAD')).toBeInTheDocument();
  });

  it('лист без регионов и без CAD ярлыков не имеет', () => {
    render(<SheetList pages={[page()]} activeIndex={0} onSelect={vi.fn()} />);
    expect(screen.queryByText('Распознан')).not.toBeInTheDocument();
    expect(screen.queryByText('CAD')).not.toBeInTheDocument();
  });

  it('только CAD или только регионы дают один ярлык', () => {
    render(
      <SheetList
        pages={[
          page({ id: 'a', index: 0, cad: true }),
          page({ id: 'b', index: 1, regionCount: 2 }),
        ]}
        activeIndex={0}
        onSelect={vi.fn()}
      />,
    );
    expect(screen.getAllByText('CAD')).toHaveLength(1);
    expect(screen.getAllByText('Распознан')).toHaveLength(1);
  });

  it('одобренный лист отличается от построенного, счётчик считает и CAD, и маски КР', () => {
    render(
      <SheetList
        pages={[
          page({ id: 'a', index: 0, cad: true, approved: true }),
          page({ id: 'b', index: 1, cad: true }),
          page({ id: 'c', index: 2, monolith: { status: 'approved', hasMasks: true } }),
          page({
            id: 'd',
            index: 3,
            cad: true,
            approved: true,
            monolith: { status: 'needs_review', hasMasks: true },
          }),
          page({ id: 'e', index: 4 }),
        ]}
        activeIndex={0}
        onSelect={vi.fn()}
      />,
    );
    expect(screen.getAllByText('Одобрен')).toHaveLength(2);
    expect(screen.getAllByText('CAD')).toHaveLength(1);
    expect(screen.getByText('Одобрено листов: 2 из 4')).toBeInTheDocument();
  });

  it('клик по листу вызывает onSelect с индексом', async () => {
    const onSelect = vi.fn();
    render(
      <SheetList
        pages={[page({ id: 'a', index: 0 }), page({ id: 'b', index: 3 })]}
        activeIndex={0}
        onSelect={onSelect}
      />,
    );
    await userEvent.click(screen.getByRole('button', { name: /Лист 4/ }));
    expect(onSelect).toHaveBeenCalledWith(3, false);
  });

  it('Ctrl + щелчок и средняя кнопка открывают лист в новой вкладке', async () => {
    const onSelect = vi.fn();
    render(
      <SheetList
        pages={[page({ id: 'a', index: 0 }), page({ id: 'b', index: 3 })]}
        activeIndex={0}
        onSelect={onSelect}
      />,
    );
    const user = userEvent.setup();
    const target = screen.getByRole('button', { name: /Лист 4/ });
    await user.keyboard('{Control>}');
    await user.click(target);
    await user.keyboard('{/Control}');
    expect(onSelect).toHaveBeenLastCalledWith(3, true);

    onSelect.mockClear();
    await user.pointer({ keys: '[MouseMiddle]', target });
    expect(onSelect).toHaveBeenCalledWith(3, true);
    expect(onSelect).toHaveBeenCalledTimes(1);
  });

  it('у листа с заголовком плана этаж идёт после номера листа', () => {
    render(
      <SheetList
        pages={[
          page({
            id: 'a',
            index: 81,
            label: '82',
            floorTitle: { corps: '9', section: '3', floors: ['14'] },
          }),
          page({ id: 'b', index: 0 }),
        ]}
        activeIndex={0}
        onSelect={vi.fn()}
      />,
    );
    const named = screen.getByTitle('Корпус 9, секция 3, 14 этаж');
    expect(named).toHaveTextContent(/^Лист 82 · К9 · С3 · 14 эт\.$/);
    expect(screen.getByText('82')).toBeInTheDocument();
    // Лист без заголовка подписан по-прежнему.
    expect(screen.getByText('Лист 1')).toBeInTheDocument();
  });

  it('без этажа из CAD после номера показывается название из штампа', () => {
    render(
      <SheetList
        pages={[
          page({ id: 'a', index: 49, title: 'План -2 этажа на отм. -6.600' }),
          page({
            id: 'b',
            index: 81,
            title: 'План 14 этажа',
            floorTitle: { corps: '9', section: '3', floors: ['14'] },
          }),
        ]}
        activeIndex={0}
        onSelect={vi.fn()}
      />,
    );
    const stamped = screen.getByTitle('План -2 этажа на отм. -6.600');
    expect(stamped).toHaveTextContent(/^Лист 50 · План -2 этажа на отм\. -6\.600$/);
    // Этаж из CAD приоритетнее штампа.
    const cad = screen.getByTitle('Корпус 9, секция 3, 14 этаж');
    expect(cad).toHaveTextContent(/^Лист 82 · К9 · С3 · 14 эт\.$/);
    expect(screen.queryByText(/План 14 этажа/)).not.toBeInTheDocument();
  });

  it('лист с маской КР показывает бейдж статуса монолита вместо «Распознан» и сохраняет CAD', () => {
    render(
      <SheetList
        pages={[
          page({
            id: 'a',
            index: 0,
            regionCount: 4,
            monolith: { status: 'ready', hasMasks: true },
          }),
          page({
            id: 'b',
            index: 1,
            regionCount: 2,
            cad: true,
            monolith: { status: 'approved', hasMasks: true },
          }),
          page({
            id: 'c',
            index: 2,
            monolith: { status: 'needs_review', hasMasks: true },
          }),
          page({
            id: 'd',
            index: 3,
            regionCount: 3,
            monolith: { status: 'ready', hasMasks: false },
          }),
        ]}
        activeIndex={0}
        onSelect={vi.fn()}
      />,
    );
    expect(screen.getByText('Размечен КР')).toBeInTheDocument();
    expect(screen.getByText('Принят КР')).toBeInTheDocument();
    expect(screen.getByText('Проверка КР')).toBeInTheDocument();
    expect(screen.getByText('CAD')).toBeInTheDocument();
    // Только лист без маски (hasMasks: false) остаётся с нейтральным «Распознан».
    expect(screen.getAllByText('Распознан')).toHaveLength(1);
  });

  it('лист-источник: этаж CAD, затем подпись источника, затем штамп; ярлыки и счётчик', () => {
    render(
      <SheetList
        pages={[
          page({
            id: 'a',
            index: 0,
            title: 'Штамп',
            source: {
              caption: 'Секция 1',
              badges: [sourceBadge('eom', 'plan'), sourceBadge('ss', 'scheme')],
            },
          }),
          page({
            id: 'b',
            index: 1,
            floorTitle: { corps: '9', section: '3', floors: ['14'] },
            source: { caption: 'Паркинг', badges: [sourceBadge('eom', 'text')] },
          }),
          page({ id: 'c', index: 2 }),
        ]}
        activeIndex={0}
        onSelect={vi.fn()}
      />,
    );
    expect(screen.getByText('В расчётах листов: 2 из 3')).toBeInTheDocument();
    expect(screen.getByTitle('Секция 1')).toHaveTextContent(/^Лист 1 · Секция 1$/);
    expect(screen.getByTitle('Корпус 9, секция 3, 14 этаж')).not.toHaveTextContent('Паркинг');
    expect(screen.getByTitle('Сети расчётов показаны на листе')).toHaveTextContent('ЭОМ · план');
    expect(screen.getByText('СС · схема')).toBeInTheDocument();
    expect(screen.getByText('ЭОМ · текст')).toBeInTheDocument();
  });
});
