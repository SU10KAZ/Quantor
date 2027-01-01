import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import type { FC } from 'react';

import {
  AR_KIND_TONES,
  arKindsOf,
  FACADE_KIND_TONES,
  facadeKindsOf,
} from '@/lib/cad/building-kinds';
import { sheetFloorTone, siteTokens, type SiteTone } from '@/lib/cad/building-viewer-colors';
import { wallMaterialOf, type ScenePlan } from '@/lib/cad/building-viewer-geometry';

const LABELS: Readonly<Record<SiteTone, string>> = {
  slab: 'Плиты',
  towerAlt: 'Плиты К2',
  podium: 'Стилобат',
  underground: 'Подземные плиты',
  monolith: 'Стены и колонны',
  masonry: 'Кладка и перегородки',
  glass: 'Окна',
  addition: 'Добавленные опоры',
  disputed: 'Спорные стены и колонны',
  estimate: 'Гипотеза до следующей плиты',
  edited: 'Высота задана вручную',
  thickening: 'Утолщения',
  assumed: 'Условная толщина или отметка',
  surface: 'Без толщины',
  opening: 'Уточнённые вырезы',
  lower: 'Нижняя зона / техподполье',
  step: 'Перепад',
  stairGap: 'Лестница: восстановлено на плане',
  upper: 'Верхняя зона',
  parking: 'Повышенный участок',
  mezzanine: 'Основная отметка',
  door: 'Двери',
  liftDoor: 'Двери лифтов',
  lintel: 'Перемычки',
  stair: 'Лестницы',
  liftShaft: 'Шахты лифтов',
  facadeCladding: 'Облицовка фасада',
  facadeBand: 'Цоколь и пояски',
  facadeCurtain: 'Витражи',
  facadeWindow: 'Окна фасада',
  facadeBalcony: 'Балконы/лоджии',
};

/** Тона, которые видны в плане сцены по маскам КР. */
export const planTones = (plan: ScenePlan | null): SiteTone[] => {
  const visible = new Set<SiteTone>();
  for (const floor of plan?.floors ?? []) {
    if (!floor.hideSlab)
      for (const level of floor.levels) visible.add(level.tone ?? floor.tone ?? 'slab');
    for (const wall of floor.maskVerticals ?? []) visible.add(wall.probe ?? 'monolith');
    for (const step of floor.stairs ?? []) visible.add(step.inferred ? 'stairGap' : 'step');
  }
  return [...visible];
};

/** Тона здания, собранного по листам. */
export const floorTones = (floors: readonly CadBuilding3dFloorRead[]): SiteTone[] => {
  const slabs = new Set<SiteTone>();
  const walls = new Set<SiteTone>();
  let glass = false;
  for (const floor of floors) {
    if (!floor.elevation_known) continue;
    slabs.add(sheetFloorTone(floor));
    for (const wall of floor.walls ?? []) {
      const material = wall.height_pending ? null : wallMaterialOf(wall.kind);
      if (material) walls.add(material);
    }
    glass ||= !!floor.windows?.length;
  }
  const ar = arKindsOf(floors).map((kind) => AR_KIND_TONES[kind]);
  const facade = facadeKindsOf(floors).map((kind) => FACADE_KIND_TONES[kind]);
  return [...slabs, ...walls, ...(glass ? (['glass'] as const) : []), ...ar, ...facade];
};

interface IModelColorsProps {
  readonly tones: readonly SiteTone[];
  /** Подписи, которые на этой вкладке точнее общих. */
  readonly labels?: Partial<Record<SiteTone, string>>;
}

/** «Цвета на модели»: одна легенда на все вкладки «Здания». */
export const ModelColors: FC<IModelColorsProps> = ({ tones, labels }) =>
  tones.length === 0 ? null : (
    <div className="grid gap-2">
      <h3 className="font-medium">Цвета на модели</h3>
      {tones.map((tone) => (
        <span className="inline-flex items-center gap-2" key={tone}>
          <span
            aria-hidden="true"
            className="size-3 shrink-0 rounded-sm"
            style={{ backgroundColor: `var(${siteTokens[tone]})` }}
          />
          {labels?.[tone] ?? LABELS[tone]}
        </span>
      ))}
    </div>
  );
