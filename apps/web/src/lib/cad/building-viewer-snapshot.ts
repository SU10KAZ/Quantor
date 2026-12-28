/**
 * Кадр модели для главной (ADR-0077): свой размер и камера, прозрачный фон. Рисуется тем же
 * рендерером, что и экран, поэтому материалы и цвета те же, а геометрия не грузится второй раз.
 */

import * as THREE from 'three';

import { fitDistance } from './building-viewer-geometry';

export const SNAPSHOT_WIDTH = 960;
export const SNAPSHOT_HEIGHT = 900;
/** Доля кадра под дом: по краям остаётся немного воздуха. */
const FILL = 0.94;

const cornersOf = ({ min, max }: THREE.Box3): THREE.Vector3[] =>
  [min.x, max.x].flatMap((x) =>
    [min.y, max.y].flatMap((y) => [min.z, max.z].map((z) => new THREE.Vector3(x, y, z))),
  );

/** Камера снимка: ракурс первого открытия, здание целиком и как можно крупнее. */
export const snapshotCamera = (
  box: THREE.Box3,
  direction: THREE.Vector3,
  fovDeg: number,
): THREE.PerspectiveCamera => {
  const aspect = SNAPSHOT_WIDTH / SNAPSHOT_HEIGHT;
  const center = box.getCenter(new THREE.Vector3());
  const radius = Math.max(1, box.getSize(new THREE.Vector3()).length() / 2);
  const distance = fitDistance(radius, fovDeg, aspect);
  const camera = new THREE.PerspectiveCamera(
    fovDeg,
    aspect,
    Math.max(0.05, distance * 0.01),
    (distance + radius) * 10,
  );
  camera.position.copy(center).addScaledVector(direction.clone().normalize(), distance);
  camera.lookAt(center);
  camera.updateMatrixWorld(true);
  // Описанная сфера оставляет у плоского или высокого дома большие поля: кадр тянется по углам.
  const reach = Math.max(
    ...cornersOf(box).map((corner) => {
      corner.project(camera);
      return Math.max(Math.abs(corner.x), Math.abs(corner.y));
    }),
  );
  if (reach > 0) camera.zoom = FILL / reach;
  camera.updateProjectionMatrix();
  return camera;
};

/**
 * Снимает сцену в отдельный холст и возвращает рендереру прежний размер. Всё до кодирования идёт
 * одной задачей: промежуточный размер на экране не виден. Вызывающий сразу перерисовывает свой кадр.
 * Браузер без WebP отдаёт PNG - формат смотрят по `type`.
 */
export const captureScene = (
  renderer: THREE.WebGLRenderer,
  scene: THREE.Scene,
  camera: THREE.Camera,
): Promise<Blob | null> => {
  const sheet = document.createElement('canvas');
  sheet.width = SNAPSHOT_WIDTH;
  sheet.height = SNAPSHOT_HEIGHT;
  const context = sheet.getContext('2d');
  if (context === null) return Promise.resolve(null);
  const ratio = renderer.getPixelRatio();
  const size = renderer.getSize(new THREE.Vector2());
  try {
    renderer.setPixelRatio(1);
    renderer.setSize(SNAPSHOT_WIDTH, SNAPSHOT_HEIGHT, false);
    renderer.render(scene, camera);
    context.drawImage(renderer.domElement, 0, 0);
  } finally {
    renderer.setPixelRatio(ratio);
    renderer.setSize(size.x, size.y, false);
  }
  return new Promise((resolve) => sheet.toBlob(resolve, 'image/webp', 0.92));
};
