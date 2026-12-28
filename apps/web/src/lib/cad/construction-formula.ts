import type { CadConstructionRead, CadOpeningRead } from '@quantor/api-client';

import { isFloorSlab, isFramePartition, KIND_LABELS, sourceLabel } from './construction-labels';
import { NO_VALUE } from './view-format';

/**
 * Формула объёма конструкции для карточки листа. Число считает движок; здесь его раскладывают на
 * множители, которые человек проверит на калькуляторе. Пересчёт идёт по показанным (округлённым)
 * числам: не дал ровно показанный итог - формулы нет, остаются только данные.
 *
 * Движок отдаёт длину без проёмов, а кладку над проёмом прибавляет к площади стены. Поэтому длина в
 * формуле - с шириной дверей, а вычет - разница между ней и площадью движка. Он больше полотна
 * двери на толщину пола: движок ведёт стену от плиты, а дверь - от чистого пола.
 */

const MM_IN_M = 1000;
/** Округление ответа сервера: длина и площадь - 3 знака, объём - 4. */
const LENGTH_STEP = 0.0005;
const VOLUME_STEP = 0.0001;
/** Больше этого пол не бывает: разница объясняется не дверью, а чем-то, чего на листе не видно. */
const MAX_FLOOR_M = 0.3;
const LENGTH_DIGITS: readonly number[] = [2, 3];

export interface IFormulaDoor {
  readonly key: string;
  /** «Дверь 900×2100», одинаковые собраны вместе. */
  readonly label: string;
  readonly count: number;
  /** Вычет всех дверей строки, м² - ровно то число, что стоит в формуле. */
  readonly areaM2: number;
}

export interface IConstructionFormula {
  /** «(5,80 × 2,80 − 1,89) × 0,20». */
  readonly text: string;
  /**
   * Откуда множители: `length` - из длины и высоты, `area` - готовая площадь стены движка (проёмы
   * есть, но по листу их вычет не разложить), `slab` - площадь плиты.
   */
  readonly basis: 'length' | 'area' | 'slab';
  /** Длина в формуле, м: у стены с дверями - вместе с проёмами. */
  readonly lengthM: number | null;
  readonly lengthDigits: number;
  readonly doors: readonly IFormulaDoor[];
  /** Насколько вычет выше полотна двери, мм: пол между плитой и порогом. */
  readonly floorMm: number;
}

/** Число с постоянным числом знаков: «5,80», а не «5,8» - множители читаются столбиком. */
export const fixedNumber = (value: number | null | undefined, digits: number): string =>
  value === null || value === undefined || !Number.isFinite(value)
    ? NO_VALUE
    : value.toLocaleString('ru-RU', {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      });

export const roundTo = (value: number, digits: number): number => {
  const factor = 10 ** digits;
  return Math.round(value * factor + 1e-6) / factor;
};

/** Знаки главного числа: у мелкого элемента два знака съели бы десятую часть объёма. */
export const totalDigits = (value: number): number => (Math.abs(value) < 1 ? 3 : 2);

/** Знаки размера из миллиметров: 2,80, но 2,795. */
const metreDigits = (mm: number): number => (Math.round(mm) % 10 === 0 ? 2 : 3);

export const metres = (mm: number): string => fixedNumber(mm / MM_IN_M, metreDigits(mm));

interface IDoorSize {
  readonly widthMm: number;
  readonly heightMm: number;
  readonly count: number;
}

/**
 * Двери конструкции по размерам. `null` - в стене есть проём, вклад которого по ответу сервера не
 * восстановить: окно, разрыв, дверь без размеров.
 */
const doorSizes = (
  openings: readonly CadOpeningRead[],
  construction: CadConstructionRead,
): readonly IDoorSize[] | null => {
  const sizes = new Map<string, IDoorSize>();
  for (const opening of openings) {
    if (opening.host_id !== construction.id) continue;
    const height = opening.door_height_mm ?? null;
    if (opening.kind !== 'door' || opening.status === 'no_data' || height === null) return null;
    const key = `${opening.width_mm}|${height}`;
    const count = (sizes.get(key)?.count ?? 0) + 1;
    sizes.set(key, { widthMm: opening.width_mm, heightMm: height, count });
  }
  return [...sizes.values()];
};

/** Показанный итог получается из показанных множителей. */
const matches = (product: number, total: number): boolean => {
  const digits = totalDigits(total);
  return roundTo(product, digits) === roundTo(total, digits);
};

const TIMES = ' × ';
const MINUS = ' − ';

/** Стена, перегородка или колонна: длина × высота, без дверей или с их вычетом. */
const lengthFormula = (
  construction: CadConstructionRead,
  openings: readonly CadOpeningRead[],
  total: number,
  depthMm: number | null,
): IConstructionFormula | null => {
  const { length_m: length, height_mm: heightMm, wall_area_m2: area } = construction.computed;
  if (length === null || heightMm === null || area === null) return null;
  const height = heightMm / MM_IN_M;
  const depth = depthMm === null ? 1 : depthMm / MM_IN_M;
  const tolerance = LENGTH_STEP * height + LENGTH_STEP;
  const depthText = depthMm === null ? '' : `${TIMES}${metres(depthMm)}`;

  if (Math.abs(length * height - area) <= tolerance) {
    for (const digits of LENGTH_DIGITS) {
      const shown = roundTo(length, digits);
      if (!matches(shown * height * depth, total)) continue;
      return {
        text: `${fixedNumber(shown, digits)}${TIMES}${metres(heightMm)}${depthText}`,
        basis: 'length',
        lengthM: shown,
        lengthDigits: digits,
        doors: [],
        floorMm: 0,
      };
    }
    return null;
  }

  // Колонна у проёма получает надпроёмную часть, но «длины с проёмом» у сечения нет.
  if (construction.kind === 'monolith_column') return null;
  const sizes = doorSizes(openings, construction);
  if (sizes === null || sizes.length === 0) return null;
  const width = sizes.reduce((sum, item) => sum + (item.count * item.widthMm) / MM_IN_M, 0);
  const leaves = sizes.reduce(
    (sum, item) => sum + (item.count * item.widthMm * item.heightMm) / MM_IN_M ** 2,
    0,
  );
  const cut = (length + width) * height - area;
  const floor = (cut - leaves) / width;
  const slack = tolerance / width;
  if (floor < -slack || floor > MAX_FLOOR_M + slack || cut > width * height + tolerance)
    return null;
  // Длина округлена до миллиметра, и пол «гуляет» на 1-3 мм: ближайший десяток в этих пределах - он.
  const tens = Math.round(floor * 100) / 100;
  const floorMm = Math.max(
    0,
    Math.round((Math.abs(tens - floor) <= slack ? tens : floor) * MM_IN_M),
  );

  for (const digits of LENGTH_DIGITS) {
    const shown = roundTo(length + width, digits);
    const doors = sizes.map((item) => ({
      key: `${item.widthMm}|${item.heightMm}`,
      label: `Дверь ${Math.round(item.widthMm)}×${Math.round(item.heightMm)}`,
      count: item.count,
      areaM2: roundTo(
        (item.count * item.widthMm * (item.heightMm + floorMm)) / MM_IN_M ** 2,
        digits,
      ),
    }));
    const net = doors.reduce((rest, door) => rest - door.areaM2, shown * height);
    if (!matches(net * depth, total)) continue;
    const inner = [
      `${fixedNumber(shown, digits)}${TIMES}${metres(heightMm)}`,
      ...doors.map((door) => fixedNumber(door.areaM2, digits)),
    ].join(MINUS);
    return {
      text: depthMm === null ? inner : `(${inner})${depthText}`,
      basis: 'length',
      lengthM: shown,
      lengthDigits: digits,
      doors,
      floorMm,
    };
  }
  return null;
};

/** Готовая площадь движка × толщина: плита нетто и стена, проёмы которой по листу не разложить. */
const areaFormula = (
  area: number | null | undefined,
  thicknessMm: number,
  volume: number,
  basis: 'area' | 'slab',
): IConstructionFormula | null => {
  if (area === null || area === undefined) return null;
  const thickness = thicknessMm / MM_IN_M;
  // Монолитная перемычка в площадь стены входит, а в её объём - нет: тут множители не сошлись бы.
  if (Math.abs(area * thickness - volume) > LENGTH_STEP * thickness + VOLUME_STEP) return null;
  const digits = LENGTH_DIGITS.find((item) => matches(roundTo(area, item) * thickness, volume));
  if (digits === undefined) return null;
  return {
    text: `${fixedNumber(area, digits)}${TIMES}${metres(thicknessMm)}`,
    basis,
    lengthM: null,
    lengthDigits: digits,
    doors: [],
    floorMm: 0,
  };
};

/** Формула конструкции по её величинам и проёмам листа; `null` - показать нечего или не сошлось. */
export const constructionFormula = (
  construction: CadConstructionRead,
  openings: readonly CadOpeningRead[],
): IConstructionFormula | null => {
  const { computed, kind } = construction;
  if (computed.status !== 'ok') return null;
  if (isFramePartition(kind)) {
    const area = computed.wall_area_m2;
    return area === null ? null : lengthFormula(construction, openings, area, null);
  }
  const { thickness_mm: thickness, volume_m3: volume } = computed;
  if (thickness === null || volume === null) return null;
  if (isFloorSlab(kind)) return areaFormula(computed.area_m2, thickness, volume, 'slab');
  return (
    lengthFormula(construction, openings, volume, thickness) ??
    areaFormula(computed.wall_area_m2, thickness, volume, 'area')
  );
};

/* ------------------------------------------------------------------- данные карточки */

export interface IConstructionFact {
  readonly label: string;
  readonly value: string;
  /** Чем число отличается от прочитанного с листа: допущение, вычет от плиты. */
  readonly note: string | null;
}

export interface IConstructionBrief {
  readonly title: string;
  /** Главное число: объём, у каркасной перегородки - площадь; `null` - не посчитано. */
  readonly total: { readonly value: string; readonly unit: 'м³' | 'м²' } | null;
  /** Почему главного числа нет. */
  readonly missing: string | null;
  readonly formula: string | null;
  readonly facts: readonly IConstructionFact[];
}

const TITLES: Readonly<Record<CadConstructionRead['kind'], string>> = {
  masonry: 'Кладка',
  monolith_wall: 'Монолитная стена',
  monolith_pylon: 'Пилон',
  monolith_column: 'Колонна',
  frame_partition: 'Перегородка ГКЛ',
  floor_slab: KIND_LABELS.floor_slab,
};

/** «Кладка 200 мм»; толщины нет - только вид. */
export const constructionName = (
  kind: CadConstructionRead['kind'],
  thicknessMm: number | null,
): string =>
  isFloorSlab(kind) || thicknessMm === null
    ? TITLES[kind]
    : `${TITLES[kind]} ${Math.round(thicknessMm)} мм`;

/** Допущение видно рядом с числом: остальные источники человеку здесь не нужны. */
const assumed = (source: CadConstructionRead['computed']['sources']['height']): string | null =>
  source === 'assumption' ? sourceLabel(source) : null;

const missingReason = ({ kind, computed }: CadConstructionRead): string => {
  const what = isFramePartition(kind) ? 'Площадь не посчитана' : 'Объём не посчитан';
  if (computed.status === 'thickness_check') return `${what}: нет толщины`;
  if (computed.status === 'height_missing') return `${what}: нет высоты`;
  return what;
};

export const constructionBrief = (
  construction: CadConstructionRead,
  openings: readonly CadOpeningRead[],
): IConstructionBrief => {
  const { computed, kind } = construction;
  const frame = isFramePartition(kind);
  const slab = isFloorSlab(kind);
  const total = frame ? computed.wall_area_m2 : computed.volume_m3;
  const formula = constructionFormula(construction, openings);
  const facts: IConstructionFact[] = [];
  const add = (label: string, value: string, note: string | null = null) =>
    facts.push({ label, value, note });

  const lengthDigits = formula?.lengthDigits ?? 2;
  const doorCount = openings.filter(
    (item) => item.host_id === construction.id && item.kind === 'door',
  ).length;
  if (slab) {
    if (computed.area_m2 != null)
      add('Площадь без отверстий', `${fixedNumber(computed.area_m2, lengthDigits)} м²`);
  } else if (computed.length_m !== null) {
    const doors = formula?.doors ?? [];
    const label =
      doors.length > 0 ? 'Длина с проёмами' : doorCount > 0 ? 'Длина без проёмов' : 'Длина';
    const digits = formula?.basis === 'length' ? lengthDigits : 2;
    add(label, `${fixedNumber(formula?.lengthM ?? computed.length_m, digits)} м`);
  }
  if (computed.height_mm !== null)
    add('Высота', `${metres(computed.height_mm)} м`, assumed(computed.sources.height));
  if (computed.thickness_mm !== null)
    add('Толщина', `${metres(computed.thickness_mm)} м`, assumed(computed.sources.thickness));
  if (formula?.basis === 'area' && computed.wall_area_m2 !== null)
    add('Площадь стены', `${fixedNumber(computed.wall_area_m2, lengthDigits)} м²`);
  if (formula && formula.doors.length > 0) {
    for (const door of formula.doors) {
      add(
        door.count > 1 ? `${door.label}, ${door.count} шт.` : door.label,
        `−${fixedNumber(door.areaM2, lengthDigits)} м²`,
        [
          formula.floorMm > 0 ? `от плиты, пол ${formula.floorMm} мм` : null,
          assumed(computed.sources.door_height),
        ]
          .filter((part) => part !== null)
          .join(', ') || null,
      );
    }
  } else if (doorCount > 0) {
    add('Двери в стене', `${doorCount} шт.`);
  }

  return {
    title: constructionName(kind, computed.thickness_mm ?? construction.thickness_nominal_mm),
    total:
      total === null
        ? null
        : { value: fixedNumber(total, totalDigits(total)), unit: frame ? 'м²' : 'м³' },
    missing: total === null ? missingReason(construction) : null,
    formula: formula?.text ?? null,
    facts,
  };
};
