/**
 * Кровля во вкладке CAD (ADR-0064): подписи, форматы и черновик состава для формы. Количества
 * считает сервер; здесь их только показывают. Проверка черновика повторяет контракт сервера
 * (`cad_roof`), сервер всё равно проверяет заново. Чистая логика без DOM и сети.
 */

import type {
  CadRoofAreaRead,
  CadRoofLayerRead,
  CadRoofLayerWrite,
  CadRoofSheetRead,
  CadRoofTemplateRead,
  CadRoofTemplateWrite,
  CadRoofWarningRead,
} from '@quantor/api-client';

import { parseDecimal } from './finish-template';
import { formatNumber } from './view-format';

export const ROOF_TEXT_MAX = 200;
export const ROOF_MAX_LAYERS = 20;
export const ROOF_MAX_COATS = 5;
export const ROOF_THICKNESS_MAX_MM = 1000;
export const ROOF_UPSTAND_MAX_MM = 1500;

export const NOT_DEFINED = 'не определено';

export type RoofWarningCode = CadRoofWarningRead['code'];

export const ROOF_WARNING_TEXTS: Readonly<Record<RoofWarningCode, string>> = {
  roof_not_computed: 'Кровля не посчитана: пересчитайте конструкции листа. Это не ноль.',
  roof_partial: 'Кровля посчитана не полностью: часть участков может отсутствовать.',
  decision_lost: 'Есть решения, не нашедшие участка.',
  decision_conflict: 'На участок пришлось два решения: такой участок не считается принятым.',
  no_template: 'Принятым участкам не задан состав: их слои в объёмы и ВОР не входят.',
  lines_unreviewed: 'Участки по линиям ещё не проверены: проверьте контуры.',
  decision_outdated: 'Контур изменился после решения: такие участки не приняты и не исключены.',
  roof_exit_sheet: 'Лист «выход на кровлю» может повторять план кровли того же корпуса.',
  parapets_not_included: 'Завод на стены и парапет не задан и в объёмы не входит.',
  slope_over_limit: 'Слой по уклону в самом толстом месте толще заданного предела.',
  rise_assumed: 'Подъём посчитан с допущением — проверьте перед приёмкой.',
  slope_labels_conflict: 'Подписанный уклон не сходится с поверхностью кровли.',
};

/** Чему противоречат подписи уклона: зависит от того, по чему посчитан подъём участков. */
export const slopeConflictText = (areas: readonly Pick<CadRoofAreaRead, 'rise'>[]): string => {
  const bases = areas.map((area) => area.rise?.basis ?? null);
  if (bases.length > 0 && bases.every((basis) => basis === 'marks' || basis === 'mixed')) {
    return 'Подписанный уклон не сходится с отметками, объём посчитан по отметкам.';
  }
  return bases.length > 0 && bases.every((basis) => basis === 'labels')
    ? 'Подписи уклона противоречат друг другу.'
    : ROOF_WARNING_TEXTS.slope_labels_conflict;
};

export const roofWarningText = (
  warning: CadRoofWarningRead,
  areas: readonly CadRoofAreaRead[],
): string =>
  warning.code === 'slope_labels_conflict'
    ? slopeConflictText(areas.filter((area) => warning.area_ids.includes(area.id)))
    : ROOF_WARNING_TEXTS[warning.code];

export const ROOF_STATUS_TEXTS: Readonly<Record<NonNullable<CadRoofSheetRead['status']>, string>> =
  {
    ok: 'Кровля посчитана',
    partial: 'Кровля посчитана частично',
    missing: 'Кровля не посчитана',
    not_roof: 'Лист не кровля',
  };

/** Площадь или объём не посчитаны - словами: это не ноль. */
export const formatRoofArea = (value: number | null): string =>
  value === null ? NOT_DEFINED : formatNumber(value, 2, 'м²');

const VOLUME_REASONS: Readonly<Record<NonNullable<CadRoofLayerRead['volume_reason']>, string>> = {
  no_thickness: 'не задана толщина',
  rise_not_computed: 'пересчитайте конструкции листа',
  rise_missing: 'подъём участка не определён',
  slope_coats: 'слой по уклону считается один раз, исправьте число слоёв в составе',
  slope_layers: 'в составе больше одного слоя по уклону',
  ramp: 'на рампе слой постоянной толщины',
};

export const formatRoofVolume = (
  layer: Pick<CadRoofLayerRead, 'volume_m3' | 'volume_reason'>,
): string => {
  if (layer.volume_m3 !== null) return formatNumber(layer.volume_m3, 2, 'м³');
  const reason = layer.volume_reason;
  return reason === null ? 'не определён' : `не определён: ${VOLUME_REASONS[reason]}`;
};

/** Толщина слоя; у слоя по уклону - наименьшая, заданная по участку названа отдельно. */
export const formatRoofThickness = (
  layer: Pick<
    CadRoofLayerRead,
    'by_slope' | 'thickness_mm' | 'template_thickness_mm' | 'thickness_by_area'
  >,
): string => {
  const title = layer.by_slope ? 'Наименьшая толщина' : 'Толщина';
  const text = `${title}: ${formatNumber(layer.thickness_mm, 1, 'мм')}`;
  if (!layer.thickness_by_area) return text;
  return `${text} — задана по участку (в составе ${formatNumber(layer.template_thickness_mm, 1, 'мм')})`;
};

const RISE_REASONS: Readonly<Record<string, string>> = {
  residual: 'отметки и уклоны не сходятся',
  assumed_levels:
    'принято, что край ската горизонтален или воронки на одной высоте, а сток идёт внутрь участка',
  axis_by_text: 'направление стока принято по подписи',
  step: 'внутри участка есть ступень',
  no_facets: 'скаты не выделены',
  no_slopes: 'на листе нет ни уклонов, ни отметок этого участка',
  undetermined: 'не хватает отметок',
  direction: 'неясно, куда сток',
  ramp: 'на рампе слоя по уклону нет',
  too_complex: 'слишком много скатов для расчёта',
  failed: 'расчёт подъёма не удался',
};
/** Новый код движка или нечитаемый подъём. */
const RISE_REASON_OTHER = 'расчёт не уверен в этом участке';

/** Причины словами: коды движка через запятую; причин нет - пустая строка. */
export const formatRiseReasons = (
  rise: Pick<NonNullable<CadRoofAreaRead['rise']>, 'reason' | 'residual_mm'>,
): string => {
  const codes = (rise.reason ?? '')
    .split(',')
    .map((code) => code.trim())
    .filter((code) => code !== '');
  const texts = codes.map((code) => {
    const text = Object.hasOwn(RISE_REASONS, code) ? RISE_REASONS[code] : undefined;
    if (text === undefined) return RISE_REASON_OTHER;
    return code === 'residual' && rise.residual_mm !== null
      ? `${text} на ${formatNumber(rise.residual_mm, 0, 'мм')}`
      : text;
  });
  return [...new Set(texts)].join('; ');
};

/** Подъём над низшей точкой участка; лист посчитан без подъёма - `null`, строки нет. */
export const formatRoofRise = (rise: CadRoofAreaRead['rise']): string | null => {
  if (rise === null) return null;
  const reasons = formatRiseReasons(rise);
  const missing = reasons === '' ? 'не определён' : `не определён: ${reasons}`;
  if (rise.status === 'missing') return missing;
  const values = [
    rise.mean_mm === null ? null : `средний ${formatNumber(rise.mean_mm, 0, 'мм')}`,
    rise.max_mm === null ? null : `наибольший ${formatNumber(rise.max_mm, 0, 'мм')}`,
  ].filter((value) => value !== null);
  if (values.length === 0) return missing;
  const check = rise.status === 'partial' ? ` (проверьте: ${reasons || RISE_REASON_OTHER})` : '';
  return values.join(', ') + check;
};

/** Отметка в метрах со знаком: «+99,050», «±0,000». */
export const formatRoofMark = (mm: number): string => {
  const text = (Math.abs(mm) / 1000).toLocaleString('ru-RU', {
    minimumFractionDigits: 3,
    maximumFractionDigits: 3,
  });
  return `${mm > 0 ? '+' : mm < 0 ? '-' : '±'}${text}`;
};

/** Отметки участка «низ–верх»; обе равны - одна; неизвестная сторона - «—». */
export const formatRoofMarks = (low: number | null, high: number | null): string => {
  if (low === null && high === null) return 'не определены';
  if (low === high && low !== null) return formatRoofMark(low);
  const side = (value: number | null) => (value === null ? '—' : formatRoofMark(value));
  return `${side(low)}–${side(high)}`;
};

/** Уклоны приходят в промилле, показываются в процентах: 15 ‰ - «1,5 %». */
export const formatRoofSlopes = (permille: readonly number[]): string =>
  permille.length === 0
    ? 'не определены'
    : permille.map((value) => formatNumber(value / 10, 1, '%')).join('; ');

/** Номера участков по порядку ведомости: в предупреждениях вместо внутренних id. */
export const roofAreaNumbers = (
  areas: readonly { readonly id: string }[],
  ids: readonly string[],
): number[] =>
  ids.flatMap((id) => {
    const index = areas.findIndex((area) => area.id === id);
    return index < 0 ? [] : [index + 1];
  });

// --- черновик состава ---

export interface IRoofLayerDraft {
  /** Стабильный ключ строки для React; на сервер не уходит. */
  readonly key: string;
  readonly work: string;
  readonly material: string;
  readonly thickness: string;
  readonly coats: string;
  readonly bySlope: boolean;
  /** Предел толщины: только у слоя по уклону. */
  readonly thicknessMax: string;
  /** Высота завода на стены и парапет: только у слоя постоянной толщины. */
  readonly upstand: string;
}

export interface IRoofDraft {
  readonly name: string;
  readonly layers: readonly IRoofLayerDraft[];
}

let keyCounter = 0;

export const emptyRoofLayer = (): IRoofLayerDraft => {
  keyCounter += 1;
  return {
    key: `roof-layer-${keyCounter}`,
    work: '',
    material: '',
    thickness: '',
    coats: '1',
    bySlope: false,
    thicknessMax: '',
    upstand: '',
  };
};

export const emptyRoofDraft = (): IRoofDraft => ({ name: '', layers: [emptyRoofLayer()] });

/** Число для поля ввода: с запятой, пустое - нет значения. */
export const draftNumber = (value: number | null | undefined): string =>
  typeof value === 'number' ? String(value).replace('.', ',') : '';

export const draftFromRoofTemplate = (template: CadRoofTemplateRead): IRoofDraft => ({
  name: template.name,
  layers: template.layers.map((layer) => ({
    ...emptyRoofLayer(),
    work: layer.work,
    material: layer.material ?? '',
    thickness: draftNumber(layer.thickness_mm),
    coats: String(layer.coats ?? 1),
    bySlope: layer.by_slope ?? false,
    thicknessMax: draftNumber(layer.thickness_max_mm),
    upstand: draftNumber(layer.upstand_mm),
  })),
});

export interface IRoofLayerProblems {
  work?: string;
  thickness?: string;
  coats?: string;
  thicknessMax?: string;
  upstand?: string;
}

export const ROOF_THICKNESS_PROBLEM = `Толщина: больше 0 и не более ${ROOF_THICKNESS_MAX_MM} мм`;

const inRange = (value: number, max: number): boolean =>
  Number.isFinite(value) && value > 0 && value <= max;

export const isRoofThickness = (value: number): boolean => inRange(value, ROOF_THICKNESS_MAX_MM);

export const roofLayerProblems = (layer: IRoofLayerDraft): IRoofLayerProblems => {
  const problems: IRoofLayerProblems = {};
  if (layer.work.trim() === '') problems.work = 'Укажите работу';
  const thickness = parseDecimal(layer.thickness);
  if (thickness !== null && !isRoofThickness(thickness)) {
    problems.thickness = ROOF_THICKNESS_PROBLEM;
  }
  // Поля, скрытые для этого вида слоя, не проверяются и на сервер не уходят.
  if (layer.bySlope) {
    const limit = parseDecimal(layer.thicknessMax);
    if (limit !== null && !isRoofThickness(limit)) {
      problems.thicknessMax = `Предел: больше 0 и не более ${ROOF_THICKNESS_MAX_MM} мм`;
    } else if (limit !== null && thickness !== null && limit < thickness) {
      problems.thicknessMax = 'Предел меньше наименьшей толщины';
    }
    return problems;
  }
  const upstand = parseDecimal(layer.upstand);
  if (upstand !== null && !inRange(upstand, ROOF_UPSTAND_MAX_MM)) {
    problems.upstand = `Завод: больше 0 и не более ${ROOF_UPSTAND_MAX_MM} мм`;
  }
  const coats = parseDecimal(layer.coats);
  if (coats === null || !Number.isInteger(coats) || coats < 1 || coats > ROOF_MAX_COATS) {
    problems.coats = `Число слоёв: целое от 1 до ${ROOF_MAX_COATS}`;
  }
  return problems;
};

export const roofNameProblem = (draft: IRoofDraft): string | undefined => {
  const length = draft.name.trim().length;
  if (length === 0) return 'Укажите название состава';
  return length > ROOF_TEXT_MAX ? `Название: не длиннее ${ROOF_TEXT_MAX} знаков` : undefined;
};

/** Подъём участка один: второй слой по уклону посчитал бы его ещё раз. */
export const isExtraSlopeLayer = (draft: IRoofDraft, key: string): boolean => {
  const slopes = draft.layers.filter((layer) => layer.bySlope);
  return slopes.findIndex((layer) => layer.key === key) > 0;
};

export const isRoofDraftValid = (draft: IRoofDraft): boolean =>
  roofNameProblem(draft) === undefined &&
  draft.layers.length >= 1 &&
  draft.layers.length <= ROOF_MAX_LAYERS &&
  draft.layers.filter((layer) => layer.bySlope).length <= 1 &&
  draft.layers.every((layer) => Object.keys(roofLayerProblems(layer)).length === 0);

const layerBody = (layer: IRoofLayerDraft): CadRoofLayerWrite => ({
  work: layer.work.trim(),
  material: layer.material.trim() === '' ? null : layer.material.trim(),
  thickness_mm: parseDecimal(layer.thickness),
  coats: layer.bySlope ? 1 : (parseDecimal(layer.coats) ?? 1),
  by_slope: layer.bySlope,
  thickness_max_mm: layer.bySlope ? parseDecimal(layer.thicknessMax) : null,
  upstand_mm: layer.bySlope ? null : parseDecimal(layer.upstand),
});

/** Тело создания и правки состава. Вызывать для проверенного черновика. */
export const toRoofBody = (draft: IRoofDraft): CadRoofTemplateWrite => ({
  name: draft.name.trim(),
  layers: draft.layers.map(layerBody),
});
