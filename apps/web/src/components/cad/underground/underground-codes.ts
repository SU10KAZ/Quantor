/**
 * Словарь причин и предупреждений подземной части (ADR-0073): код сервера -> что сделать. Все тексты
 * кодов - только здесь. Незнакомый код показывается общей фразой: сервер может узнать новую причину
 * раньше портала.
 */

import { isAbsent, type Part, type PartKind, type PartReason, type Warning } from './types';
import { NOT_DEFINED, formatArea, formatLength, partsCount } from './underground-texts';

type Named = Pick<Part, 'id' | 'name'>;
type Flagged = Pick<Part, 'kind' | 'overlaps_with' | 'params'>;

const BOTTOM_TEXTS: Partial<Record<PartKind, string>> = {
  yard_wall: 'Введите отметки верха плиты двора.',
};

const overlapText = (part: Flagged, parts: readonly Named[]): string => {
  const names = parts
    .filter((item) => part.overlaps_with.includes(item.id))
    .map((item) => `«${item.name}»`);
  return names.length > 0
    ? `Это место уже занято: ${names.join(', ')}. Оставьте один участок.`
    : 'Это место занято дважды. Оставьте один участок.';
};

/** Все известные коды: новый код в контракте сервера без текста здесь не соберётся. */
const REASONS: Readonly<
  Record<PartReason, string | ((part: Flagged, parts: readonly Named[]) => string)>
> = {
  source_missing: 'Укажите источник: без него участок в итог не входит.',
  geometry_missing: 'Размеры листа неизвестны: лист ещё не подготовлен.',
  calibration_missing: 'Задайте масштаб листа.',
  calibration_changed: 'Масштаб листа изменили: проверьте площадь и подтвердите.',
  geometry_invalid: 'Контур пересекает сам себя: обведите заново.',
  size_missing: (part) => (part.kind === 'shelf' ? 'Введите ширину.' : 'Введите высоту.'),
  rows_missing: 'Введите размеры скосов.',
  zero_missing: 'Введите отметку нуля в настройках объекта.',
  raise_missing: 'Введите заведение на стены в настройках объекта.',
  bottom_missing: (part) =>
    BOTTOM_TEXTS[part.kind] ?? 'Введите верх плиты в настройках объекта или низ этой стены.',
  ground_missing: 'Введите отметки земли.',
  top_missing: 'Введите отметки верха стены.',
  height_negative: 'Верх стены не выше низа: проверьте отметки.',
  ground_below_bottom: 'Земля ниже низа стены: проверьте отметки земли и плиты.',
  doors_too_wide: 'Двери не помещаются на стене: проверьте ширину и место.',
  door_place_missing: 'Стену режет стык листов: укажите место каждой двери.',
  outside_joint: 'Участок целиком за линией стыка: его считают на соседнем листе.',
  sheets_not_joined:
    'Участок не в итоге: такие есть и на другом листе, без связи листов одно место можно ' +
    'посчитать дважды. Укажите в настройках стык (обоим листам нужен масштаб) или разные места.',
  parts_overlap: overlapText,
};

/** У места, где по проекту ничего нет, площади нет: те же причины говорят о длине и отметке. */
const ABSENT_REASONS: Readonly<Record<string, string>> = {
  source_missing: 'Укажите источник: лист или разрез, где это видно.',
  calibration_changed: 'Масштаб листа изменили: проверьте длину и подтвердите.',
  sheets_not_joined:
    'Такие участки есть и на другом листе, а как листы связаны, не указано. Укажите в настройках ' +
    'стык (обоим листам нужен масштаб) или разные места.',
};

const UNKNOWN_REASON = 'Площадь под вопросом: проверьте размеры и обводку участка.';
const UNKNOWN_WARNING = 'Проверьте введённые данные';

/** Почему у участка нет площади или он не вошёл в итог - сразу с тем, что сделать. */
export const reasonText = (reason: string, part: Flagged, parts: readonly Named[]): string => {
  if (isAbsent(part) && Object.hasOwn(ABSENT_REASONS, reason)) {
    return ABSENT_REASONS[reason] ?? UNKNOWN_REASON;
  }
  const known: Readonly<Record<string, (typeof REASONS)[PartReason]>> = REASONS;
  const text = Object.hasOwn(known, reason) ? known[reason] : undefined;
  if (text === undefined) return UNKNOWN_REASON;
  return typeof text === 'string' ? text : text(part, parts);
};

/** Принять можно то, что войдёт в итог; новый масштаб листа подтверждает само принятие. */
export const canAccept = (part: Pick<Part, 'area_m2' | 'reasons'>): boolean =>
  part.area_m2 !== null && part.reasons.every((reason) => reason === 'calibration_changed');

interface IWarningEntry {
  /** Из-за этого сервер считает итог неполным; иначе - просьба проверить. */
  readonly blocking: boolean;
  readonly text: (warning: Warning) => string;
  /** Другой выход, если на чертеже всё верно. */
  readonly hint?: string;
}

const ABSENT_HINT =
  'Если по проекту их там нет, проведите линию, отметьте «Здесь по проекту нет» и примите участок.';

const count = (warning: Warning): string => partsCount(warning.part_ids?.length ?? 0);

/** Плита отрезана площадью, участок - длиной. */
const lost = (warning: Warning): string => {
  const { value_m: metres, value_m2: area } = warning;
  const known = [
    ...(area === null || area === undefined ? [] : [formatArea(area)]),
    ...(metres === null || metres === undefined ? [] : [formatLength(metres)]),
  ];
  return known.length > 0 ? known.join(' и ') : NOT_DEFINED;
};

const WARNINGS: Readonly<Record<Warning['code'], IWarningEntry>> = {
  part_undefined: { blocking: true, text: (item) => `Нужно доделать: ${count(item)}` },
  unreviewed: { blocking: true, text: (item) => `Не проверено: ${count(item)}` },
  no_template: { blocking: true, text: (item) => `Принято без состава: ${count(item)}` },
  sheets_not_joined: { blocking: true, text: () => 'Не указано, как стыкуются листы' },
  parts_overlap: {
    blocking: true,
    text: () => 'Одно место обведено дважды: такие участки в итог не вошли',
  },
  joint_broken: {
    blocking: true,
    text: () => 'Стык листов не сходится: проверьте точки стыка и масштаб обоих листов',
  },
  joint_short: {
    blocking: true,
    text: () => 'Точки стыка ближе 10 м: отметьте точки дальше друг от друга',
  },
  joint_turned: {
    blocking: false,
    text: () => 'Листы на стыке развёрнуты: проверьте порядок точек 1 и 2',
  },
  joint_cut_lost: {
    blocking: true,
    text: (item) => `За стыком участок не продолжен на соседнем листе: ${lost(item)}`,
  },
  slabs_overlap_slightly: {
    blocking: false,
    text: (item) =>
      `Плиты двух листов накладываются: дважды посчитано ${formatArea(item.value_m2 ?? null)}`,
  },
  slope_overlaps_kept: {
    blocking: false,
    text: (item) =>
      `Скосы посчитаны без вычета наложений, это допущение: ${formatArea(item.value_m2 ?? null)}`,
  },
  slab_missing: { blocking: true, text: () => 'Не обведён низ плиты' },
  walls_gap: {
    blocking: true,
    text: (item) => `Вдоль плиты не проведены стены: ${formatLength(item.value_m ?? null)}`,
    hint: ABSENT_HINT,
  },
  edges_gap: {
    blocking: true,
    text: (item) => `Вдоль плиты не проведены края: ${formatLength(item.value_m ?? null)}`,
    hint: ABSENT_HINT,
  },
  absent_conflict: {
    blocking: true,
    text: (item) =>
      `Отмечено «по проекту нет», но линия там проведена: ${formatLength(item.value_m ?? null)}. Оставьте одно`,
  },
  parts_absent: {
    blocking: false,
    text: (item) => `По проекту нет стен или краёв: ${formatLength(item.value_m ?? null)}`,
  },
  sheets_not_linked: {
    blocking: true,
    text: () => 'Листы плиты и стен не связаны: пропуски проверить нельзя. Укажите стык листов',
  },
  yard_wall_overlaps_wall: {
    blocking: true,
    text: (item) =>
      `Стена двора начинается ниже верха стены под двором: дважды посчитано ${formatArea(item.value_m2 ?? null)}`,
  },
  roof_upstand: {
    blocking: false,
    text: (item) =>
      `Кровля тоже заводится на стены дворов (${(item.names ?? []).join(', ')}): проверьте, не посчитано ли дважды`,
  },
};

const entryOf = (code: string): IWarningEntry | undefined => {
  const known: Readonly<Record<string, IWarningEntry>> = WARNINGS;
  return Object.hasOwn(known, code) ? known[code] : undefined;
};

export const isBlocking = (warning: Pick<Warning, 'code'>): boolean =>
  entryOf(warning.code)?.blocking ?? false;

export const warningText = (warning: Warning): string =>
  entryOf(warning.code)?.text(warning) ?? UNKNOWN_WARNING;

export const warningHint = (warning: Pick<Warning, 'code'>): string | undefined =>
  entryOf(warning.code)?.hint;
