import type { CadMonolithMaskElementRead, CadMonolithSheetRead } from '@quantor/api-client';

import {
  fixedNumber,
  type IConstructionBrief,
  type IConstructionFact,
} from './construction-formula';

/**
 * Данные выбранного контура КР. Главное число - площадь движка: объём он по контуру не отдаёт, и
 * интерфейс его не досчитывает.
 */

type Details = Readonly<Record<string, unknown>>;

const numbersOf = (details: Details, ...keys: readonly string[]): readonly number[] => {
  for (const key of keys) {
    const raw = details[key];
    const values = (Array.isArray(raw) ? raw : [raw]).filter(
      (item): item is number => typeof item === 'number' && Number.isFinite(item) && item > 0,
    );
    if (values.length > 0) return [...new Set(values)];
  }
  return [];
};

const millimetres = (values: readonly number[], glue = ' / '): string =>
  `${values.map((value) => String(Math.round(value))).join(glue)} мм`;

const nameOf = (details: Details): string | null => {
  for (const key of ['mark', 'name']) {
    const raw = details[key];
    if (typeof raw === 'number') return String(raw);
    if (typeof raw === 'string' && raw.trim() !== '') return raw.trim();
  }
  return null;
};

export const maskElementBrief = (
  element: CadMonolithMaskElementRead,
  label: string,
  sheet: Pick<CadMonolithSheetRead, 'scale_confirmed'>,
): IConstructionBrief => {
  const details: Details = element.details ?? {};
  const facts: IConstructionFact[] = [];
  const add = (name: string, value: string) => facts.push({ label: name, value, note: null });

  const mark = nameOf(details);
  if (mark !== null) add('Марка', mark);
  const thickness = numbersOf(details, 'thickness_mm', 'mm', 'thickness');
  if (thickness.length > 0) add('Толщина', millimetres(thickness));
  const width = numbersOf(details, 'width_mm', 'b_mm')[0];
  const depth = numbersOf(details, 'h_mm')[0];
  const length = numbersOf(details, 'length_mm')[0];
  if (width !== undefined && depth !== undefined) add('Сечение', millimetres([width, depth], '×'));
  else if (width !== undefined && length !== undefined)
    add('Размер', millimetres([width, length], '×'));
  if (length !== undefined && (width === undefined || depth !== undefined))
    add('Длина', millimetres([length]));
  const height = numbersOf(details, 'height_mm')[0];
  if (height !== undefined) add('Высота', millimetres([height]));

  const area = element.area_m2 ?? null;
  const known = area !== null && Number.isFinite(area) && area > 0;
  return {
    title: label,
    total: known ? { value: fixedNumber(area, 2), unit: 'м²' } : null,
    missing: known
      ? null
      : sheet.scale_confirmed
        ? 'Площадь не посчитана'
        : 'Площадь не посчитана: масштаб листа не подтверждён',
    formula: null,
    facts,
  };
};
