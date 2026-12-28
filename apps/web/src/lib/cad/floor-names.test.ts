import { expect, it } from 'vitest';

import { elevationText, shortFloorName } from './floor-names';

it.each([
  ['К9 · С3 · 5 эт. (по листу «5, 7 эт.»)', 'К9 · С3', '5 этаж'],
  ['К9 · С3 · -1 эт.', 'К9 · С3', '−1 этаж'],
  ['К9 · С3 · 5, 7 эт.', 'К9 · С3', '5, 7 эт.'],
  ['Кровля', 'К9 · С3', 'Кровля'],
  ['1 этаж К2', null, '1 этаж К2'],
])('«%s» в корпусе «%s» - «%s»', (label, group, name) => {
  expect(shortFloorName(label, group)).toBe(name);
});

it('отметка - с запятой и знаком', () => {
  expect([45000, -3200, 0].map(elevationText)).toEqual(['+45,000', '−3,200', '0,000']);
});
