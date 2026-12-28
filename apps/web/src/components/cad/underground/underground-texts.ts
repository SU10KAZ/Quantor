/**
 * Подземная гидроизоляция (ADR-0073): подписи и форматы. Площади считает сервер, здесь их только
 * показывают; `null` - «не определено», а не ноль. Чистая логика без DOM и сети.
 */

import type { CadUndergroundSumRead } from '@quantor/api-client';

import { cadErrorText } from '@/lib/cad/errors';
import { formatNumber } from '@/lib/cad/view-format';
import { extractCode, extractMessage } from '@/lib/errors';
import { countOf } from '@/lib/format';

import type { Decision, JointMode, PartKind, WallLocation } from './types';

export const NOT_DEFINED = 'не определено';

const DECISIONS: Readonly<Record<Decision, string>> = {
  accepted: 'принято',
  excluded: 'не считаем',
};

export const decisionLabel = (decision: Decision | null): string =>
  decision === null ? 'не проверено' : DECISIONS[decision];

export interface ISection {
  readonly key: string;
  readonly title: string;
  readonly hint: string;
  readonly kinds: readonly PartKind[];
}

export const SECTIONS: readonly ISection[] = [
  {
    key: 'slab',
    title: 'Низ плиты',
    hint: 'Обведите фундаментную плиту по наружному контуру.',
    kinds: ['slab'],
  },
  {
    key: 'slopes',
    title: 'Скосы и приямки',
    hint: 'Обводить не нужно: введите размеры. Считается только прибавка к площади плиты в плане.',
    kinds: ['slope'],
  },
  {
    key: 'edges',
    title: 'Края и полки',
    hint: 'Край — высота торца плиты. Полка — выступ плиты за стену.',
    kinds: ['edge', 'shelf'],
  },
  {
    key: 'walls',
    title: 'Стены в грунте',
    hint: 'Наружные стены подземной части от верха фундаментной плиты.',
    kinds: ['wall'],
  },
  {
    key: 'yards',
    title: 'Стены в засыпке дворов',
    hint: 'Стены секций от верха плиты двора до земли.',
    kinds: ['yard_wall'],
  },
  {
    key: 'steps',
    title: 'Уступы плиты',
    hint: 'Перепады низа фундаментной плиты, уступы плиты двора и бока рампы.',
    kinds: ['step', 'deck_step'],
  },
];

export const KIND_LABELS: Readonly<Record<PartKind, string>> = {
  slab: 'Плита',
  slope: 'Скосы',
  edge: 'Край плиты',
  shelf: 'Полка плиты',
  wall: 'Стена',
  yard_wall: 'Стена двора',
  step: 'Уступ низа плиты',
  deck_step: 'Уступ плиты двора',
};

/** Чем подтверждают «по проекту здесь нет»: и подсказка поля, и ошибка пустого. */
export const ABSENT_SOURCE: Readonly<Partial<Record<PartKind, string>>> = {
  wall: 'Лист или разрез, где видно, что стены нет',
  edge: 'Лист или разрез, где видно, что края нет',
};

/** Подпись такого места на листе. */
export const ABSENT_LABELS: Readonly<Partial<Record<PartKind, string>>> = {
  wall: 'стены нет',
  edge: 'края нет',
};

export const LOCATIONS: readonly WallLocation[] = ['facade', 'yard', 'ramp', 'roof_strip'];

export const LOCATION_LABELS: Readonly<Record<WallLocation, string>> = {
  facade: 'У фасада, до земли',
  yard: 'Под плитой двора',
  ramp: 'У въезда',
  roof_strip: 'Под полосой кровельного ковра',
};

export const JOINT_MODES: readonly JointMode[] = ['cut', 'overlay', 'separate'];

export const JOINT_LABELS: Readonly<Record<JointMode, string>> = {
  cut: 'Листы продолжают друг друга',
  overlay: 'Одно место на двух листах',
  separate: 'На листах разные места',
};

const PARTS_FORMS = ['участок', 'участка', 'участков'] as const;

export const partsCount = (count: number): string => countOf(count, PARTS_FORMS);

export const formatArea = (value: number | null): string =>
  value === null ? NOT_DEFINED : formatNumber(value, 2, 'м²');

export const formatLength = (value: number | null): string =>
  value === null ? NOT_DEFINED : formatNumber(value, 2, 'м');

/** Сумма; `null` - складывать нечего. */
export const formatSum = (sum: CadUndergroundSumRead | null, empty: string): string =>
  sum === null ? empty : formatArea(sum.area_m2);

const metres = (mm: number): string =>
  (Math.abs(mm) / 1000).toLocaleString('ru-RU', {
    minimumFractionDigits: 3,
    maximumFractionDigits: 4,
    useGrouping: false,
  });

/** Отметка от нуля, как на чертеже: «−1,500», «+3,200», «0,000». */
export const formatElevation = (mm: number): string => {
  if (mm === 0) return metres(0);
  return `${mm < 0 ? '−' : '+'}${metres(mm)}`;
};

/** Абсолютная отметка (ноль здания, земля): плюс на чертеже не пишут. */
export const formatAbsolute = (mm: number): string => `${mm < 0 ? '−' : ''}${metres(mm)}`;

/**
 * Отказ записи. Сервер называет строку и причину («Строка 2: скосы сходятся…») - его текст точнее
 * словаря.
 */
export const undergroundErrorText = (error: unknown): string => {
  if (Array.isArray((error as { detail?: unknown } | null)?.detail)) {
    return 'Сервер не принял данные: проверьте заполненные поля.';
  }
  const code = extractCode(error);
  if (code === 'NOT_FOUND') return 'Участок, лист или состав уже удалены: проверьте список.';
  return code === 'VALIDATION_FAILED' || code === 'GEOMETRY_INVALID'
    ? (extractMessage(error) ?? cadErrorText(error))
    : cadErrorText(error);
};
