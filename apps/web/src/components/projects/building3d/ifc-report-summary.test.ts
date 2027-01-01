import { describe, expect, it } from 'vitest';

import { groupSkipped } from './ifc-report-summary';

describe('groupSkipped', () => {
  it('для пустого списка не возвращает категорий', () => {
    expect(groupSkipped([])).toEqual([]);
  });

  it('суммирует count, заменяет пропуск и null единицей и сохраняет ноль', () => {
    expect(
      groupSkipped([
        { reason: 'Проём не вырезан', count: 4 },
        { reason: 'Проем не подтверждён' },
        { reason: 'Нет проёма', count: null },
        { reason: 'Проём не найден', count: 0 },
        { reason: 'Нет тел', count: 0 },
      ]),
    ).toEqual([{ label: 'Проёмы', count: 6 }]);
  });

  it('учитывает составную причину только в первой подходящей категории', () => {
    expect(
      groupSkipped([
        { reason: 'Толщина плиты неизвестна, высота стены не подтверждена', count: 3 },
        { reason: 'Не определена высота проёма' },
      ]),
    ).toEqual([
      { label: 'Проёмы', count: 1 },
      { label: 'Высоты стен/колонн', count: 3 },
    ]);
  });

  it('отделяет дефекты геометрии от видов без контуров', () => {
    expect(
      groupSkipped([
        { reason: 'Пересечения рёбер', count: 2 },
        { reason: 'Касания границ' },
        { reason: 'Шипы на границе плиты' },
        { reason: 'Вырожденные контуры' },
        { reason: 'Вид без контуров', count: 3 },
      ]),
    ).toEqual([
      { label: 'Пустые виды / нет плана', count: 3 },
      { label: 'Геометрия контуров', count: 5 },
    ]);
  });

  it('выводит девять категорий в постоянном порядке независимо от порядка строк', () => {
    expect(
      groupSkipped([
        { reason: 'Вид не одобрен' },
        { reason: 'Контур вырожден' },
        { reason: 'Не удалось выделить план' },
        { reason: 'На проверке у человека' },
        { reason: 'Нет отметки' },
        { reason: 'Место неоднозначно' },
        { reason: 'Нет толщины плиты' },
        { reason: 'Стена или колонна не построена' },
        { reason: 'Проём не вырезан' },
      ]),
    ).toEqual([
      { label: 'Проёмы', count: 1 },
      { label: 'Высоты стен/колонн', count: 1 },
      { label: 'Толщины плит', count: 1 },
      { label: 'Сетка осей', count: 1 },
      { label: 'Отметки', count: 1 },
      { label: 'На проверке у человека', count: 1 },
      { label: 'Пустые виды / нет плана', count: 1 },
      { label: 'Геометрия контуров', count: 1 },
      { label: 'Прочее', count: 1 },
    ]);
  });

  it('объединяет неизвестные причины в «Прочее»', () => {
    expect(
      groupSkipped([{ reason: 'Вид не одобрен' }, { reason: 'Край не подтверждён', count: 2 }]),
    ).toEqual([{ label: 'Прочее', count: 3 }]);
  });
});
