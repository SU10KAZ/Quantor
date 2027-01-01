import type { CadBuilding3dFloorRead } from '@quantor/api-client';

/**
 * Цвета здания в 3D - одна таблица на вкладки «Здания», 3D этажа в рабочей области, план маски и
 * легенды: одна и та же конструкция не меняет цвет от экрана к экрану. Значения - токены CSS.
 */
export const siteTokens = {
  slab: '--site-tower',
  towerAlt: '--site-tower-alt',
  underground: '--site-underground',
  podium: '--site-podium',
  /** Материалы - те же токены, что у слоёв и контуров на плане листа. */
  monolith: '--cad-construction-monolith',
  masonry: '--cad-construction-masonry',
  /** Стекло окна: тот же токен, что в 3D этажа. */
  glass: '--cad-layer-9',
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
  /** Ступени, восстановленные на месте разрыва плана. */
  stairGap: '--site-thickening',
  upper: '--site-upper',
  parking: '--site-parking',
  mezzanine: '--site-mezzanine',
  /** Элементы АР; дверь и перемычка - те же токены, что в 3D этажа. */
  door: '--site-opening',
  liftDoor: '--cad-layer-7',
  lintel: '--site-assumed',
  stair: '--site-step',
  liftShaft: '--site-lower',
  /** Оболочка фасада: те же токены, что у слоёв на листе фасада. */
  facadeCladding: '--cad-layer-8',
  facadeBand: '--cad-layer-4',
  facadeCurtain: '--cad-layer-1',
  facadeWindow: '--cad-layer-9',
  facadeBalcony: '--cad-layer-6',
} as const;
export type SiteTone = keyof typeof siteTokens;
export type ArTone = 'door' | 'liftDoor' | 'lintel' | 'stair' | 'liftShaft';
export type FacadeTone =
  'facadeCladding' | 'facadeBand' | 'facadeCurtain' | 'facadeWindow' | 'facadeBalcony';
export type SlabTone = Exclude<
  SiteTone,
  | 'monolith'
  | 'masonry'
  | 'glass'
  | 'addition'
  | 'disputed'
  | 'estimate'
  | 'edited'
  | 'stairGap'
  | ArTone
  | FacadeTone
>;

export interface IBuildingViewerColors extends Readonly<Record<SiteTone, string>> {
  /** Подмешивается к цвету выбранного и наведённого этажа. */
  readonly accent: string;
  /** Выбранный элемент: не акцент, им уже оттеняется выбранный этаж. */
  readonly picked: string;
  readonly muted: string;
}

/** Доля акцента у выбранного и наведённого этажа: материал остаётся узнаваемым. */
export const SELECTED_TINT = 0.3;
export const HOVER_TINT = 0.35;

/** Янтарный тон тел с непринятых листов; он же в легенде. */
export const REVIEW_TONE = 'thickening' satisfies SiteTone;
/** Доля обычного оттенка выбора: полный синий акцент увёл бы янтарный в серо-розовый. */
export const REVIEW_TINT_SHARE = 0.5;

/** Элемент АР по допущению и непринятый элемент фасада - бледные, как стекло-кандидат. */
export const AR_CANDIDATE_OPACITY = 0.22;
/** Шахта лифта - пустота: сквозь неё видны стены и двери. */
export const LIFT_SHAFT_OPACITY = 0.35;

export const arOpacity = (tone: ArTone | FacadeTone, candidate: boolean): number => {
  if (candidate) return AR_CANDIDATE_OPACITY;
  return tone === 'liftShaft' ? LIFT_SHAFT_OPACITY : 1;
};

/** Цвет слоя «Балки» на плане КР (MONOLITH_LAYERS). */
export const MASK_BEAM_COLOR = '#4d7c0f';

const TOKENS = { ...siteTokens, accent: '--accent', picked: '--cad-pick', muted: '--muted' };
const FALLBACK_COLOR = 'gray';

export const readBuildingViewerColors = (): IBuildingViewerColors => {
  const style = typeof document === 'undefined' ? null : getComputedStyle(document.documentElement);
  // Three.js не разбирает CSS light-dark(). Тему уже выбрал браузер.
  const read = (token: string) => {
    const raw = style?.getPropertyValue(token).trim() || FALLBACK_COLOR;
    if (!raw.startsWith('light-dark(')) return raw;
    const probe = document.createElement('span');
    probe.style.color = raw;
    probe.hidden = true;
    document.body.appendChild(probe);
    const resolved = getComputedStyle(probe).color;
    probe.remove();
    return resolved;
  };
  return Object.fromEntries(
    Object.entries(TOKENS).map(([name, token]) => [name, read(token)]),
  ) as Record<keyof typeof TOKENS, string>;
};

/** Верх плиты ниже этой отметки, мм, - подземный этаж; плита первого этажа лежит чуть ниже нуля. */
const UNDERGROUND_TOP_MM = -1500;

/** Тон плиты этажа, у которого нет зоны из общей модели КР: те же корпуса и подземная часть. */
export const floorTone = (corps: string | null, topMm: number): SlabTone => {
  if (topMm < UNDERGROUND_TOP_MM) return 'underground';
  return corps === '2' ? 'towerAlt' : 'slab';
};

export const sheetFloorTone = (
  floor: Pick<CadBuilding3dFloorRead, 'corps' | 'base_z_mm'>,
): SlabTone => floorTone(floor.corps, floor.base_z_mm);
