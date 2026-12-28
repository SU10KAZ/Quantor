/**
 * Черновик состава подземной части. Помещений и завода на стены у него нет: заведение - настройка
 * объекта. Остальные поля и проверки - те же, что у составов мокрых помещений.
 */

import type { CadWaterproofingTemplateWrite } from '@quantor/api-client';

import {
  emptyTemplateDraft,
  templateBody,
  templateProblems,
  type IWetTemplateDraft,
  type WetTemplateProblems,
} from '@/components/cad/wet/wet-template';

export type UndergroundTemplateDraft = Omit<IWetTemplateDraft, 'upstand' | 'classes' | 'owners'>;

/** Поля, которых у подземного состава нет, - чтобы проверить черновик общей проверкой. */
const whole = (draft: UndergroundTemplateDraft): IWetTemplateDraft => ({
  ...draft,
  upstand: '0',
  classes: ['bathroom'],
  owners: ['mop'],
});

export const emptyUndergroundTemplate = (): UndergroundTemplateDraft => {
  const { name, work, material, coats, thickness, basis } = emptyTemplateDraft();
  return { name, work, material, coats, thickness, basis };
};

export const undergroundTemplateProblems = (draft: UndergroundTemplateDraft): WetTemplateProblems =>
  templateProblems(whole(draft));

/** Тело создания и правки без области; `null` - черновик заполнен не до конца. */
export const undergroundTemplateBody = (
  draft: UndergroundTemplateDraft,
): Pick<
  CadWaterproofingTemplateWrite,
  'name' | 'work' | 'material' | 'coats' | 'thickness_mm' | 'basis'
> | null => {
  const body = templateBody(whole(draft));
  if (body === null) return null;
  const { name, work, material, coats, thickness_mm, basis } = body;
  return { name, work, material, coats, thickness_mm, basis };
};
