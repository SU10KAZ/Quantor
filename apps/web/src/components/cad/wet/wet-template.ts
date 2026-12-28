/**
 * Черновик состава гидроизоляции (ADR-0072). Чисел-заготовок нет: их вводит человек по проекту.
 * Проверка повторяет контракт сервера (`cad_waterproofing`), сервер всё равно проверяет заново.
 */

import type {
  CadWaterproofingTemplateRead,
  CadWaterproofingTemplateWrite,
} from '@quantor/api-client';

import { parseDecimal } from '@/lib/cad/finish-template';

import type { Basis, RoomOwner, WetRoomClass } from './wet-texts';

export const TEXT_MAX = 200;
export const MAX_COATS = 5;
export const THICKNESS_MAX_MM = 1000;
export const UPSTAND_MAX_MM = 1500;

export interface IWetTemplateDraft {
  readonly name: string;
  readonly work: string;
  readonly material: string;
  readonly coats: string;
  readonly thickness: string;
  readonly upstand: string;
  readonly basis: Basis | null;
  readonly classes: readonly WetRoomClass[];
  readonly owners: readonly RoomOwner[];
}

export const emptyTemplateDraft = (
  classes: readonly WetRoomClass[] = [],
  owners: readonly RoomOwner[] = [],
): IWetTemplateDraft => ({
  name: '',
  work: '',
  material: '',
  coats: '',
  thickness: '',
  upstand: '',
  basis: null,
  classes,
  owners,
});

const draftNumber = (value: number | null): string =>
  value === null ? '' : String(value).replace('.', ',');

export const draftFromTemplate = (template: CadWaterproofingTemplateRead): IWetTemplateDraft => ({
  name: template.name,
  work: template.work,
  material: template.material,
  coats: String(template.coats),
  thickness: draftNumber(template.thickness_mm),
  upstand: draftNumber(template.upstand_mm),
  basis: template.basis,
  classes: template.room_classes,
  owners: template.owners,
});

export type WetTemplateProblems = Partial<Record<keyof IWetTemplateDraft, string>>;

const textProblem = (value: string, empty: string): string | undefined => {
  const length = value.trim().length;
  if (length === 0) return empty;
  return length > TEXT_MAX ? `Не длиннее ${TEXT_MAX} знаков` : undefined;
};

const coatsProblem = (raw: string): string | undefined => {
  const value = parseDecimal(raw);
  return value !== null && Number.isInteger(value) && value >= 1 && value <= MAX_COATS
    ? undefined
    : `Целое число от 1 до ${MAX_COATS}`;
};

const thicknessProblem = (raw: string): string | undefined => {
  const value = parseDecimal(raw);
  return value === null || (value > 0 && value <= THICKNESS_MAX_MM)
    ? undefined
    : `Больше 0 и не более ${THICKNESS_MAX_MM} мм`;
};

const upstandProblem = (raw: string): string | undefined => {
  const value = parseDecimal(raw);
  if (value === null) return 'Укажите высоту; 0 — на стены не заводится';
  return value >= 0 && value <= UPSTAND_MAX_MM ? undefined : `От 0 до ${UPSTAND_MAX_MM} мм`;
};

export const templateProblems = (draft: IWetTemplateDraft): WetTemplateProblems => {
  const all: readonly (readonly [keyof IWetTemplateDraft, string | undefined])[] = [
    ['name', textProblem(draft.name, 'Укажите название')],
    ['work', textProblem(draft.work, 'Укажите работу')],
    ['material', textProblem(draft.material, 'Укажите материал')],
    ['coats', coatsProblem(draft.coats)],
    ['thickness', thicknessProblem(draft.thickness)],
    ['upstand', upstandProblem(draft.upstand)],
    ['basis', draft.basis === null ? 'Укажите основание' : undefined],
    ['classes', draft.classes.length === 0 ? 'Отметьте хотя бы один вид' : undefined],
    ['owners', draft.owners.length === 0 ? 'Отметьте, чьи помещения' : undefined],
  ];
  return Object.fromEntries(all.filter(([, problem]) => problem !== undefined));
};

/** Тело создания и правки; `null` - черновик заполнен не до конца. */
export const templateBody = (
  draft: IWetTemplateDraft,
): Omit<CadWaterproofingTemplateWrite, 'scope'> | null => {
  const coats = parseDecimal(draft.coats);
  const upstand = parseDecimal(draft.upstand);
  if (
    Object.keys(templateProblems(draft)).length > 0 ||
    draft.basis === null ||
    coats === null ||
    upstand === null
  ) {
    return null;
  }
  return {
    name: draft.name.trim(),
    work: draft.work.trim(),
    material: draft.material.trim(),
    coats,
    thickness_mm: parseDecimal(draft.thickness),
    upstand_mm: upstand,
    basis: draft.basis,
    room_classes: [...draft.classes],
    owners: [...draft.owners],
  };
};
