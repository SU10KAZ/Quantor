/**
 * Кровля во вкладке CAD (ADR-0064): подписи, форматы и черновик состава для формы. Количества
 * считает сервер; здесь их только показывают. Проверка черновика повторяет контракт сервера
 * (`cad_roof`), сервер всё равно проверяет заново. Чистая логика без DOM и сети.
 */

import type {
  CadRoofLayer,
  CadRoofLayerRead,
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
  parapets_not_included: 'Заходы на парапеты в объёмы не входят.',
};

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

export const formatRoofVolume = (
  layer: Pick<CadRoofLayerRead, 'volume_m3' | 'by_slope'>,
): string => {
  if (layer.volume_m3 !== null) return formatNumber(layer.volume_m3, 2, 'м³');
  return layer.by_slope ? 'по уклону, не определён' : 'не определён';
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
  };
};

export const emptyRoofDraft = (): IRoofDraft => ({ name: '', layers: [emptyRoofLayer()] });

export const draftFromRoofTemplate = (template: CadRoofTemplateRead): IRoofDraft => ({
  name: template.name,
  layers: template.layers.map((layer) => ({
    ...emptyRoofLayer(),
    work: layer.work,
    material: layer.material ?? '',
    thickness:
      typeof layer.thickness_mm === 'number' ? String(layer.thickness_mm).replace('.', ',') : '',
    coats: String(layer.coats ?? 1),
    bySlope: layer.by_slope ?? false,
  })),
});

export interface IRoofLayerProblems {
  work?: string;
  thickness?: string;
  coats?: string;
}

export const roofLayerProblems = (layer: IRoofLayerDraft): IRoofLayerProblems => {
  const problems: IRoofLayerProblems = {};
  if (layer.work.trim() === '') problems.work = 'Укажите работу';
  const thickness = parseDecimal(layer.thickness);
  if (
    thickness !== null &&
    !(Number.isFinite(thickness) && thickness > 0 && thickness <= ROOF_THICKNESS_MAX_MM)
  ) {
    problems.thickness = `Толщина: больше 0 и не более ${ROOF_THICKNESS_MAX_MM} мм`;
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

export const isRoofDraftValid = (draft: IRoofDraft): boolean =>
  roofNameProblem(draft) === undefined &&
  draft.layers.length >= 1 &&
  draft.layers.length <= ROOF_MAX_LAYERS &&
  draft.layers.every((layer) => Object.keys(roofLayerProblems(layer)).length === 0);

const layerBody = (layer: IRoofLayerDraft): CadRoofLayer => ({
  work: layer.work.trim(),
  material: layer.material.trim() === '' ? null : layer.material.trim(),
  thickness_mm: parseDecimal(layer.thickness),
  coats: parseDecimal(layer.coats) ?? 1,
  by_slope: layer.bySlope,
});

/** Тело создания и правки состава. Вызывать для проверенного черновика. */
export const toRoofBody = (draft: IRoofDraft): CadRoofTemplateWrite => ({
  name: draft.name.trim(),
  layers: draft.layers.map(layerBody),
});
