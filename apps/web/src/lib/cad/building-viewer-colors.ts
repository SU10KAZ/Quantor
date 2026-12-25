/** Цвета просмотрщика объекта: только из токенов темы. */

export interface IBuildingViewerColors extends Partial<Record<SiteTone, string>> {
  readonly accent: string;
  /** Выбранный элемент: не акцент, им уже красится выбранный этаж. */
  readonly picked: string;
  readonly muted: string;
  readonly slab: string;
  readonly masonry: string;
  readonly monolith: string;
  /** Стекло окна: тот же токен, что в 3D этажа. */
  readonly glass: string;
}

export const siteTokens = {
  slab: '--site-tower',
  towerAlt: '--site-tower-alt',
  underground: '--site-underground',
  podium: '--site-podium',
  monolith: '--site-wall',
  addition: '--site-addition',
  disputed: '--site-disputed',
  estimate: '--site-thickening',
  edited: '--site-addition',
  thickening: '--site-thickening',
  surface: '--site-surface',
  assumed: '--site-assumed',
  opening: '--site-opening',
  lower: '--site-lower',
  step: '--site-step',
  upper: '--site-upper',
  parking: '--site-parking',
  mezzanine: '--site-mezzanine',
} as const;
export type SiteTone = keyof typeof siteTokens;
export type SlabTone = Exclude<
  SiteTone,
  'monolith' | 'addition' | 'disputed' | 'estimate' | 'edited'
>;
const FALLBACK_COLOR = 'gray';

/** Цвета только из токенов темы: плита, кладка и монолит - как в 3D этажа. */
export const readBuildingViewerColors = (): IBuildingViewerColors => {
  if (typeof document === 'undefined') {
    return {
      accent: FALLBACK_COLOR,
      picked: FALLBACK_COLOR,
      muted: FALLBACK_COLOR,
      slab: FALLBACK_COLOR,
      masonry: FALLBACK_COLOR,
      monolith: FALLBACK_COLOR,
      glass: FALLBACK_COLOR,
    };
  }
  const style = getComputedStyle(document.documentElement);
  const token = (name: string): string => style.getPropertyValue(name).trim() || FALLBACK_COLOR;
  return {
    accent: token('--accent'),
    picked: token('--cad-pick'),
    muted: token('--muted'),
    slab: token('--border-strong'),
    masonry: token('--cad-construction-masonry'),
    monolith: token('--cad-construction-monolith'),
    glass: token('--cad-layer-9'),
    step: token('--site-step'),
    assumed: token('--site-thickening'),
    addition: token('--success'),
    disputed: token('--danger'),
    thickening: token('--warning'),
  };
};

export const readSiteColors = (): IBuildingViewerColors => {
  const style = getComputedStyle(document.documentElement);
  return {
    ...readBuildingViewerColors(),
    ...Object.fromEntries(
      Object.entries(siteTokens).map(([name, token]) => [
        name,
        style.getPropertyValue(token).trim() || FALLBACK_COLOR,
      ]),
    ),
  };
};
