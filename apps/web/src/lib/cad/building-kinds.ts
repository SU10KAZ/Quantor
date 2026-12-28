import type { CadBuilding3dFloorRead } from '@quantor/api-client';

import { wallMaterialOf } from './building-viewer-geometry';

/** Виды конструкций, которые можно скрыть на модели по листам; плиты держат этаж и видны всегда. */
export type BuildingKind = 'monolith' | 'masonry' | 'windows';

export const withoutKinds = (
  floors: readonly CadBuilding3dFloorRead[],
  off: ReadonlySet<BuildingKind>,
): readonly CadBuilding3dFloorRead[] =>
  off.size === 0
    ? floors
    : floors.map((floor) => ({
        ...floor,
        walls: floor.walls?.filter((wall) => {
          const material = wallMaterialOf(wall.kind);
          return material === null || !off.has(material);
        }),
        windows: off.has('windows') ? [] : floor.windows,
      }));
