/**
 * Числа из полей. Размеры на чертеже - в мм, отметки и расстояния вдоль участка - в метрах со
 * знаком; сервер принимает мм. Пустое поле - `null`, не число - `NaN`.
 */

export const HEIGHT_MAX_MM = 100_000;
export const SIZE_MAX_MM = 1_000_000;
export const RAISE_MAX_MM = 1500;
/** Сервер допускает больше; предел ловит отметку, введённую в миллиметрах вместо метров. */
const ELEVATION_MAX_M = 500;
const ABSOLUTE_MAX_M = 10_000;
const DISTANCE_MAX_M = 1000;

export const parseNumber = (raw: string): number | null => {
  const text = raw.replace(/\s/g, '').replace(/[−–—]/g, '-').replace(/^±/, '').replace(',', '.');
  if (text === '') return null;
  return /^[+-]?\d+(\.\d+)?$/.test(text) ? Number(text) : Number.NaN;
};

/** Метры из поля в мм; тысячные доли мм - ошибка двоичной записи, а не размер. */
export const metresToMm = (raw: string): number | null => {
  const value = parseNumber(raw);
  return value === null ? null : Math.round(value * 1_000_000) / 1000;
};

/** Число в поле: запятая и настоящий минус, как на чертеже. */
export const numberField = (value: number | null | undefined): string =>
  value === null || value === undefined ? '' : String(value).replace('-', '−').replace('.', ',');

const metresField = (mm: number): string => {
  const text = (Math.abs(mm) / 1000).toFixed(4).replace(/0$/, '').replace('.', ',');
  return mm < 0 ? `−${text}` : text;
};

/** Отметка в поле: «−1,500»; у отметки от нуля плюс пишут, у абсолютной - нет. */
export const elevationField = (mm: number | null | undefined, absolute: boolean): string => {
  if (mm === null || mm === undefined) return '';
  return !absolute && mm > 0 ? `+${metresField(mm)}` : metresField(mm);
};

export const distanceField = (mm: number): string => numberField(mm / 1000);

/** Почему число не подходит; пустое поле - не ошибка, если оно не обязательно. */
export const sizeProblem = (
  raw: string,
  max: number,
  required: boolean,
  allowZero = false,
): string | undefined => {
  const value = parseNumber(raw);
  if (value === null) return required ? 'Введите размер' : undefined;
  const low = allowZero ? value >= 0 : value > 0;
  if (low && value <= max) return undefined;
  return allowZero ? `Число от 0 до ${max} мм` : `Число больше 0 и не больше ${max} мм`;
};

export const elevationProblem = (
  raw: string,
  absolute: boolean,
  required: boolean,
): string | undefined => {
  const value = parseNumber(raw);
  if (value === null) return required ? 'Введите отметку' : undefined;
  if (Math.abs(value) <= (absolute ? ABSOLUTE_MAX_M : ELEVATION_MAX_M)) return undefined;
  return absolute ? 'Отметка в метрах, например 158,400' : 'Отметка в метрах, например −1,500';
};

export const distanceProblem = (raw: string): string | undefined => {
  const value = parseNumber(raw);
  if (value === null) return 'Введите расстояние';
  return Math.abs(value) <= DISTANCE_MAX_M ? undefined : 'Расстояние в метрах, например 12,5';
};

export const countProblem = (raw: string, max: number): string | undefined => {
  const value = parseNumber(raw);
  return value !== null && Number.isInteger(value) && value >= 1 && value <= max
    ? undefined
    : 'Целое число от 1';
};
