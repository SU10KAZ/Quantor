import * as THREE from 'three';

import type { Point2 } from './building3d-geometry';
import type { IFloor3dHighlight } from './floor3d-geometry';

/** Габарит выделенных конструкций, проёмов и отверстий в координатах сцены; `null` - выделения нет. */
export const highlightBounds = (targets: readonly IFloor3dHighlight[]): THREE.Box3 | null => {
  const box = new THREE.Box3();
  const add = (contour: readonly Point2[], ...levels: readonly number[]): void => {
    for (const [u, v] of contour)
      for (const y of levels) box.expandByPoint(new THREE.Vector3(u, y, -v));
  };
  for (const target of targets) {
    if (target.kind === 'hole') {
      add(target.spec.contour, target.spec.y);
      continue;
    }
    const { shell, extraParts = [], yBottom, yTop } = target.spec;
    add(shell, yBottom, yTop);
    for (const part of extraParts) add(part.shell, yBottom, yTop);
  }
  return box.isEmpty() ? null : box;
};
