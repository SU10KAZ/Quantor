import { CAD_FEATURE } from '@/lib/cad/access';
import { CONSISTENCY_FEATURE } from '@/lib/consistency/access';
import { MODEL_FEATURE } from '@/lib/model/model-access';
import { TENDER_VERSIONS_FEATURE } from '@/lib/tender-versions';

/**
 * Путь инженера по проекту: шаги по порядку, куда идти и одна строка «что сделать».
 * Шаг закрытого флагом раздела не показывается; номера считаются по видимым шагам.
 */

export type ProjectStepKey = 'documents' | 'building' | 'model';

export interface IProjectStep {
  readonly key: ProjectStepKey;
  readonly title: string;
  /** Что сделать на шаге: коротко, без точки. */
  readonly hint: string;
  readonly href: string;
}

export interface IProjectLink {
  readonly label: string;
  readonly href: string;
}

type Features = Readonly<Record<string, boolean | undefined>>;

const on = (features: Features, flag: string): boolean => features[flag] === true;

export const projectSteps = (projectId: string, features: Features): IProjectStep[] => {
  const base = `/projects/${projectId}`;
  const steps: (IProjectStep | null)[] = [
    {
      key: 'documents',
      title: 'Документы',
      hint: 'загрузите PDF и IFC',
      href: base,
    },
    on(features, CAD_FEATURE)
      ? {
          key: 'building',
          title: 'Здание',
          hint: 'этажи из листов в 3D',
          href: `${base}/building3d`,
        }
      : null,
    on(features, MODEL_FEATURE)
      ? {
          key: 'model',
          title: 'Модель здания',
          hint: 'из IFC; утвердите версию',
          href: `${base}/model`,
        }
      : null,
  ];
  return steps.filter((step): step is IProjectStep => step !== null);
};

/**
 * Следующий шаг после `current` с другим адресом: шаг с тем же адресом следующим не считается.
 * Шага нет или он последний - `null`.
 */
export const nextProjectStep = (
  steps: readonly IProjectStep[],
  current: ProjectStepKey,
): IProjectStep | null => {
  const at = steps.findIndex((step) => step.key === current);
  if (at < 0) return null;
  const here = steps[at]?.href;
  return steps.slice(at + 1).find((step) => step.href !== here) ?? null;
};

/** Разделы проекта вне основного пути: открываются по надобности. */
export const projectExtraLinks = (projectId: string, features: Features): IProjectLink[] => {
  const base = `/projects/${projectId}`;
  return [
    on(features, CONSISTENCY_FEATURE) ? { label: 'Каркас здания', href: `${base}/frame` } : null,
    on(features, TENDER_VERSIONS_FEATURE)
      ? { label: 'Версии тендера', href: `${base}/versions` }
      : null,
    on(features, CAD_FEATURE) ? { label: 'Замечания', href: `${base}/remarks` } : null,
    on(features, CAD_FEATURE) ? { label: 'ВОР', href: `${base}/vor` } : null,
  ].filter((link): link is IProjectLink => link !== null);
};
