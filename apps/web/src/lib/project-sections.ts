import { CAD_FEATURE } from '@/lib/cad/access';
import { CONSISTENCY_FEATURE } from '@/lib/consistency/access';
import { MODEL_FEATURE } from '@/lib/model/model-access';
import { TENDER_EXCHANGE_FEATURE } from '@/lib/tender/access';
import { TENDER_VERSIONS_FEATURE } from '@/lib/tender-versions';

/**
 * Страницы проекта: разделы и то, что лежит в «Ещё». Закрытое флагом не показывается.
 */

export type ProjectSectionKey = 'summary' | 'sheets' | 'building' | 'ifc' | 'volumes' | 'remarks';

export const PROJECT_SECTION_LABELS: Readonly<Record<ProjectSectionKey, string>> = {
  summary: 'Обзор',
  sheets: 'Листы',
  building: 'Здание',
  ifc: 'Проверка IFC',
  volumes: 'Объёмы',
  remarks: 'Замечания',
};

/** Название одно и в меню «Ещё», и в заголовке страницы. */
export const PROJECT_MORE_LABELS = {
  agents: 'Агенты и настройки',
  underground: 'Подземная гидроизоляция',
  frame: 'Этажи и корпуса',
  passports: 'Сведения о листах',
  questions: 'Вопросы к документации',
  versions: 'Версии тендера',
  release: 'База для TENDER',
  calcs: 'Расчёты TENDER',
} as const;

type Features = Readonly<Record<string, boolean | undefined>>;

export interface IProjectLink {
  readonly label: string;
  readonly href: string;
}

export interface IProjectSection extends IProjectLink {
  readonly key: ProjectSectionKey;
  /** Подпись на телефоне, где полная не помещается; доступное имя ссылки - всегда `label`. */
  readonly shortLabel?: string;
}

/** Страница IFC открыта там же, где выгрузка: оба флага. */
export const isIfcEnabled = (features: Features): boolean =>
  features[CAD_FEATURE] === true && features['cad.ifc_export'] === true;

/** Выгрузка: «Получить IFC». */
export const ifcExportHref = (projectId: string): string =>
  `/projects/${projectId}/building3d?download=ifc`;

/** «Проверка IFC»: один адрес для списка, обзора и разделов проекта. */
export const ifcCheckHref = (projectId: string): string =>
  `/projects/${projectId}/building3d?check=1`;

export const projectSections = (
  projectId: string,
  features: Features,
  sheetsHref: string | null,
): readonly IProjectSection[] => {
  const base = `/projects/${projectId}`;
  const cad = features[CAD_FEATURE] === true;
  const hrefs: readonly (readonly [ProjectSectionKey, string | null])[] = [
    ['summary', base],
    ['sheets', sheetsHref],
    ['building', cad ? `${base}/building3d` : null],
    ['volumes', cad ? `${base}/vor` : null],
    ['remarks', cad ? `${base}/remarks` : null],
  ];
  return hrefs.flatMap(([key, href]) =>
    href === null
      ? []
      : [
          {
            key,
            label: PROJECT_SECTION_LABELS[key],
            href,
          },
        ],
  );
};

const undergroundLink = (base: string, features: Features): readonly IProjectLink[] =>
  features[CAD_FEATURE] === true
    ? [{ label: PROJECT_MORE_LABELS.underground, href: `${base}/underground` }]
    : [];

const frameLink = (base: string, features: Features): readonly IProjectLink[] =>
  features[CONSISTENCY_FEATURE] === true
    ? [{ label: PROJECT_MORE_LABELS.frame, href: `${base}/frame` }]
    : [];

const versionsLink = (base: string, features: Features): readonly IProjectLink[] =>
  features[TENDER_VERSIONS_FEATURE] === true
    ? [{ label: PROJECT_MORE_LABELS.versions, href: `${base}/versions` }]
    : [];

/** Пункты «Ещё»: страницы проекта вне разделов, каждая - за своим флагом. */
export const projectMoreLinks = (
  projectId: string,
  features: Features,
  /** Право `tender.calc.read`: без него на странице расчётов доступна только вкладка токенов. */
  canReadCalcs: boolean,
): readonly IProjectLink[] => {
  const base = `/projects/${projectId}`;
  return [
    ...(features[CAD_FEATURE] === true
      ? [{ label: PROJECT_MORE_LABELS.agents, href: `${base}/agents` }]
      : []),
    ...undergroundLink(base, features),
    ...frameLink(base, features),
    ...(features[CONSISTENCY_FEATURE] === true
      ? [
          { label: PROJECT_MORE_LABELS.passports, href: `${base}/sheets` },
          { label: PROJECT_MORE_LABELS.questions, href: `${base}/doc-questions` },
        ]
      : []),
    ...versionsLink(base, features),
    ...(features[MODEL_FEATURE] === true
      ? [{ label: PROJECT_MORE_LABELS.release, href: `${base}/model` }]
      : []),
    ...(features[TENDER_EXCHANGE_FEATURE] === true
      ? [
          {
            label: PROJECT_MORE_LABELS.calcs,
            href: canReadCalcs ? `${base}/calcs` : `${base}/calcs?tab=tokens`,
          },
        ]
      : []),
  ];
};

const SECTION_BY_SEGMENT: Readonly<Record<string, ProjectSectionKey>> = {
  '': 'summary',
  workspace: 'sheets',
  building3d: 'building',
  ifc: 'building',
  vor: 'volumes',
  remarks: 'remarks',
};

export interface IProjectRoute {
  readonly projectId: string;
  /** `null` - страница из «Ещё». */
  readonly section: ProjectSectionKey | null;
}

/** Проект и раздел по адресу; `null` - страница вне проекта. */
export const projectRoute = (pathname: string | null): IProjectRoute | null => {
  const [root, projectId, segment = ''] = (pathname ?? '').split('/').filter(Boolean);
  // `/projects/new` - окно создания поверх списка, а не проект.
  if (root !== 'projects' || projectId === undefined || projectId === 'new') return null;
  return { projectId, section: SECTION_BY_SEGMENT[segment] ?? null };
};
