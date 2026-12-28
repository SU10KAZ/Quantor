import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, describe, expect, it, vi } from 'vitest';

import { sourceBadge } from '@/lib/tender/sources';

import { SheetList, reviewProgress, sheetGroupOf, type ISheetListPage } from './SheetList';

/** Список листов: раскрыто то, что ждёт человека; у строки - значок, этаж и раздел. */

const page = (overrides: Partial<ISheetListPage> = {}): ISheetListPage => ({
  id: 'sheet-1',
  index: 0,
  label: null,
  state: null,
  ...overrides,
});

beforeAll(() => {
  // jsdom не реализует scrollIntoView.
  Element.prototype.scrollIntoView = vi.fn();
});

const approvedMask = { status: 'approved', hasMasks: true } as const;

/** Подписи строк группы без её заголовка; группы нет - тест падает на её поиске. */
const rowsOf = (name: string): (string | null)[] =>
  within(screen.getByRole('region', { name }))
    .getAllByRole('button')
    .filter((row) => !row.hasAttribute('aria-expanded'))
    .map((row) => row.textContent);

const header = (name: string) => screen.getByRole('button', { name });

describe('sheetGroupOf и reviewProgress', () => {
  it.each([
    ['ждёт проверки', page({ state: 'review' }), 'review'],
    ['принят', page({ state: 'done' }), 'reviewed'],
    ['с ошибкой', page({ state: 'failed' }), 'failed'],
    ['считается', page({ state: 'running' }), 'running'],
    ['не запускался', page({ state: 'idle' }), 'rest'],
    ['расчёт ещё не прочитан', page({ state: null }), 'rest'],
    ['контуры КР приняты при любом состоянии', page({ monolith: approvedMask }), 'reviewed'],
    [
      'расчёт листа принят, контуры КР нет',
      page({ state: 'done', monolith: { status: 'ready', hasMasks: true } }),
      'review',
    ],
    [
      'непроверенные контуры КР во время расчёта',
      page({ state: 'running', monolith: { status: 'needs_review', hasMasks: true } }),
      'review',
    ],
    [
      'строка КР без контуров не ждёт решения',
      page({ state: 'idle', monolith: { status: 'ready', hasMasks: false } }),
      'rest',
    ],
    [
      'строка КР без контуров: решает состояние сервера',
      page({ state: 'failed', monolith: { status: 'approved', hasMasks: false } }),
      'failed',
    ],
    [
      'задание тома КР идёт, контуров и расчёта листа нет',
      page({ monolith: { status: 'pending', hasMasks: false, volumeRunning: true } }),
      'running',
    ],
    [
      'отказ КР без контуров, лист не считали',
      page({ state: 'idle', monolith: { status: 'failed', hasMasks: false } }),
      'failed',
    ],
  ] as const)('%s', (_name, sheet, group) => {
    expect(sheetGroupOf(sheet)).toBe(group);
  });

  it('счётчик: принятые из всех, кроме непосчитанных; ошибка и расчёт в знаменателе', () => {
    expect(
      reviewProgress([
        page({ state: 'done' }),
        page({ state: 'review' }),
        page({ monolith: approvedMask }),
        page({ state: 'failed' }),
        page({ state: 'running' }),
        page({ state: 'idle' }),
        page(),
      ]),
    ).toEqual({ done: 2, total: 5 });
    expect(reviewProgress([page()])).toEqual({ done: 0, total: 0 });
  });
});

describe('SheetList', () => {
  it('сначала то, что ждёт проверки; остальные группы - строкой с числом и раскрываются', async () => {
    const user = userEvent.setup();
    render(
      <SheetList
        pages={[
          page({ id: 'a', index: 0 }),
          page({ id: 'b', index: 1, state: 'done' }),
          page({ id: 'c', index: 2, state: 'review' }),
          page({ id: 'd', index: 3, state: 'failed' }),
          page({ id: 'e', index: 4, state: 'review' }),
          page({ id: 'f', index: 5, state: 'running' }),
        ]}
        activeIndex={0}
        onSelect={vi.fn()}
      />,
    );
    expect(screen.getAllByRole('heading', { level: 2 }).map((item) => item.textContent)).toEqual([
      'Проверить, 2',
      'Ошибка, 1',
      'Считаются, 1',
      'Приняты, 1',
      'Не посчитаны, 1',
    ]);
    expect(rowsOf('Проверить')).toEqual(['Лист 3', 'Лист 5']);
    // Группа открытого листа тоже раскрыта: он всегда на виду.
    expect(rowsOf('Не посчитаны')).toEqual(['Лист 1']);
    for (const name of ['Ошибка', 'Считаются', 'Приняты']) expect(rowsOf(name)).toEqual([]);

    await user.click(header('Приняты, 1'));
    expect(header('Приняты, 1')).toHaveAttribute('aria-expanded', 'true');
    expect(rowsOf('Приняты')).toEqual(['Лист 2']);
    await user.click(header('Проверить, 2'));
    expect(rowsOf('Проверить')).toEqual([]);
  });

  it('длинная группа показывает часть строк с открытым листом, «Показать все» - остальное', async () => {
    const user = userEvent.setup();
    render(
      <SheetList
        pages={Array.from({ length: 23 }, (_, index) =>
          page({ id: `s${index}`, index, state: 'review' }),
        )}
        activeIndex={14}
        onSelect={vi.fn()}
      />,
    );
    expect(rowsOf('Проверить')).toEqual([
      ...Array.from({ length: 10 }, (_, at) => `Лист ${at + 11}`),
      'Показать все, 23',
    ]);
    expect(screen.getByRole('button', { current: true })).toHaveTextContent('Лист 15');
    await user.click(screen.getByRole('button', { name: 'Показать все, 23' }));
    expect(rowsOf('Проверить')).toHaveLength(23);
    expect(screen.queryByRole('button', { name: /Показать все/ })).toBeNull();
  });

  it('открытый лист сменил группу - список снова прокручивается к нему', () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    const list = (state: ISheetListPage['state'], otherState: ISheetListPage['state']) => (
      <SheetList
        pages={[page({ id: 'a', index: 0, state }), page({ id: 'b', index: 1, state: otherState })]}
        activeIndex={0}
        onSelect={vi.fn()}
      />
    );
    const { rerender } = render(list(null, null));
    expect(scroll).toHaveBeenCalledTimes(1);
    // Переехал другой лист: открытый на месте, прокручивать незачем.
    rerender(list(null, 'done'));
    expect(scroll).toHaveBeenCalledTimes(1);
    rerender(list('running', 'done'));
    expect(scroll).toHaveBeenCalledTimes(2);
    expect(scroll.mock.contexts.at(-1)).toHaveAttribute('aria-current', 'true');
    rerender(list('review', 'done'));
    expect(scroll).toHaveBeenCalledTimes(3);
  });

  it('пустая секция не показывается; у строки только значок, слово состояния не повторяется', () => {
    render(
      <SheetList
        pages={[
          page({ id: 'a', index: 0, state: 'done' }),
          page({ id: 'b', index: 1, state: 'review' }),
        ]}
        activeIndex={0}
        onSelect={vi.fn()}
      />,
    );
    expect(screen.queryByRole('region', { name: 'Ошибка' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Не посчитаны' })).toBeNull();
    for (const text of ['CAD', 'На проверку', 'Принят', 'Одобрен']) {
      expect(screen.queryByText(text)).toBeNull();
    }
    // Без слова рядом значок называет состояние сам.
    for (const name of ['Проверить', 'Принят']) {
      expect(screen.getByRole('img', { name })).toHaveAttribute('title', name);
    }
    expect(screen.getByRole('button', { name: /^Принят.*Лист 1$/ })).toBeInTheDocument();
    expect(screen.queryByText(/Одобрено листов/)).toBeNull();
  });

  it('ни один лист не посчитан: список сплошной, без групп и значков', () => {
    render(
      <SheetList
        pages={[page({ id: 'a', index: 0 }), page({ id: 'b', index: 1 })]}
        activeIndex={0}
        onSelect={vi.fn()}
      />,
    );
    expect(screen.queryByRole('region')).toBeNull();
    expect(screen.queryByRole('heading')).toBeNull();
    expect(screen.getAllByRole('button')).toHaveLength(2);
    // Состояния сплошного списка могут быть ещё не известны: «Не посчитан» было бы выдумкой.
    expect(screen.queryByRole('img')).toBeNull();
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

  it('строка - этаж с чертежа, корпус и секция; полное имя и номер листа - в подсказке', () => {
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
    expect(screen.getByTitle(/^Корпус 9, секция 3, 14 этаж Лист 82\./)).toHaveTextContent(
      /^14 этаж · К9 · С3$/,
    );
    // Лист без заголовка подписан номером.
    expect(screen.getByText('Лист 1')).toBeInTheDocument();
  });

  it('без этажа с чертежа имя берётся из штампа; этаж с чертежа главнее', () => {
    render(
      <SheetList
        pages={[
          page({ id: 'a', index: 49, title: 'План -2 этажа на отм. -6.600' }),
          page({
            id: 'b',
            index: 81,
            title: 'План 15 этажа',
            floorTitle: { corps: '9', section: '3', floors: ['14'] },
          }),
        ]}
        activeIndex={0}
        onSelect={vi.fn()}
      />,
    );
    expect(screen.getByTitle(/^План -2 этажа на отм\. -6\.600 /)).toHaveTextContent(/^−2 этаж$/);
    expect(screen.getByTitle(/^Корпус 9, секция 3, 14 этаж /)).toHaveTextContent(
      /^14 этаж · К9 · С3$/,
    );
    expect(screen.queryByText(/15 этаж/)).not.toBeInTheDocument();
  });

  it('одинаковые имена различает номер листа, у остальных его нет', () => {
    render(
      <SheetList
        pages={[
          page({ id: 'a', index: 3, title: 'План 5 этажа' }),
          page({ id: 'b', index: 8, title: 'План 5 этажа' }),
          page({ id: 'c', index: 9, title: 'План кровли' }),
        ]}
        activeIndex={3}
        onSelect={vi.fn()}
      />,
    );
    expect(screen.getAllByRole('button').map((row) => row.textContent)).toEqual([
      '5 этажл. 4',
      '5 этажл. 9',
      'Кровля',
    ]);
  });

  it('состояние листа с контурами КР говорит группа: своего ярлыка у строки нет', () => {
    render(
      <SheetList
        pages={[
          page({ id: 'a', index: 0, monolith: { status: 'ready', hasMasks: true } }),
          page({
            id: 'b',
            index: 1,
            state: 'done',
            monolith: { status: 'approved', hasMasks: true },
          }),
          page({ id: 'c', index: 2, monolith: { status: 'needs_review', hasMasks: true } }),
          page({ id: 'd', index: 3, monolith: { status: 'ready', hasMasks: false } }),
        ]}
        activeIndex={1}
        onSelect={vi.fn()}
      />,
    );
    // `ready` - контуры построены, человек их не принимал.
    expect(rowsOf('Проверить')).toEqual(['Лист 1', 'Лист 3']);
    expect(rowsOf('Приняты')).toEqual(['Лист 2']);
    expect(screen.queryByText(/КР/)).toBeNull();
    expect(screen.queryByText('Распознан')).toBeNull();
  });

  it('раздел документа - пометкой у каждой строки; не определился - пометки нет', () => {
    const pages = [
      page({ id: 'a', index: 0, monolith: approvedMask }),
      page({ id: 'b', index: 1, state: 'review' }),
    ];
    const { rerender } = render(
      <SheetList pages={pages} activeIndex={0} section="ar" onSelect={vi.fn()} />,
    );
    expect(screen.getAllByText('АР')).toHaveLength(2);
    expect(screen.getByRole('button', { name: /Лист 2.*Раздел АР/ })).toBeInTheDocument();
    // По наличию контуров раздел не угадывается.
    rerender(<SheetList pages={pages} activeIndex={0} section={null} onSelect={vi.fn()} />);
    expect(screen.queryByText(/Раздел/)).toBeNull();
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
    expect(screen.getByTitle(/^Секция 1 Лист 1\./)).toHaveTextContent(
      /^Секция 1ЭОМ · планСС · схема$/,
    );
    expect(screen.getByTitle(/^Корпус 9, секция 3, 14 этаж /)).not.toHaveTextContent('Паркинг');
    expect(screen.getByTitle('Сети расчётов показаны на листе')).toHaveTextContent('ЭОМ · план');
    expect(screen.getByText('СС · схема')).toBeInTheDocument();
    expect(screen.getByText('ЭОМ · текст')).toBeInTheDocument();
  });
});
