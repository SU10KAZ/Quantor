import * as THREE from 'three';
import { describe, expect, it } from 'vitest';

import { nearOnScreen } from './thin-pick';

const camera = new THREE.PerspectiveCamera(40, 800 / 600, 0.1, 1000);
camera.position.set(0, 0, 10);
camera.updateMatrixWorld();

/** Вертикальные отрезки в плоскости `z`, смещённые по X. */
const segments = (...at: [number, number][]) => ({
  positions: new Float32Array(at.flatMap(([x, z]) => [x, -1, z, x, 1, z])),
  owners: new Int32Array(at.map((_, i) => i)),
});
const aim = { camera, width: 800, height: 600, x: 400, y: 300 };
/** Метров на пиксель в плоскости z = 0. */
const PX = (2 * 10 * Math.tan((20 * Math.PI) / 180)) / 600;

describe('попадание по тонким линиям', () => {
  it('в пределах допуска, расстояние - в пикселях экрана', () => {
    const found = nearOnScreen(segments([5 * PX, 0], [8 * PX, 0]), new THREE.Matrix4(), aim, 6);
    expect(found.map((item) => item.owner)).toEqual([0]);
    expect(found[0]?.px).toBeCloseTo(5);
    expect(found[0]?.depth).toBeCloseTo(10);
    expect(found[0]?.point.x).toBeCloseTo(5 * PX);
  });

  it('за камерой не в счёт, пересекающий ближнюю плоскость отсекается', () => {
    expect(nearOnScreen(segments([0, 20]), new THREE.Matrix4(), aim, 6)).toEqual([]);
    const through = {
      positions: new Float32Array([0, 0, 0, 0, 0, 20]),
      owners: new Int32Array([0]),
    };
    expect(nearOnScreen(through, new THREE.Matrix4(), aim, 6)).toHaveLength(1);
  });
});
