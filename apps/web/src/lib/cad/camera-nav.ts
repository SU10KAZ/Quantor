import * as THREE from 'three';

import { attachPivotOrbit, type IPivotOrbitOptions } from './pivot-orbit';

/**
 * Камера 3D-видов поверх `OrbitControls`: вращение вокруг выбранного объекта и приближение без остановки.
 *
 * Приближение. `OrbitControls` сдвигает камеру к курсору на долю расстояния до цели, поэтому у самой цели
 * шаг тает до нуля и камера замирает. Здесь цель перед каждым шагом ставится на глубину поверхности под
 * курсором, но не ближе `step`: вплотную камера идёт ровным шагом, проходит поверхность насквозь и
 * дальше меряет расстояние до следующей.
 *
 * Вращение. Поворот считает `OrbitControls` (мышь, касание, инерция), а этот модуль переносит его центр в
 * выбранную точку: поворот вокруг другой точки отличается только сдвигом камеры и цели.
 */

const WORLD_UP = new THREE.Vector3(0, 1, 0);
const ORIGIN = new THREE.Vector3(0, 0, 0);
/** Луч в модель - не чаще: на большом здании он дороже кадра. */
const PICK_MS = 120;
/** Следующий луч не раньше, чем через столько его собственных длительностей. */
const PICK_SHARE = 8;
const PICK_MOVE_PX = 4;
/** Ближняя плоскость - доля расстояния до цели: иначе деталь вплотную срезается. */
const NEAR_SHARE = 0.02;
const NEAR_MIN = 0.01;
/** Ближняя плоскость меняется ступенями: каждая правка пересчитывает проекцию. */
const NEAR_HYSTERESIS = 0.15;
const ZOOM_SPEED = 1.5;

/** Поворот взгляда от смещения `before` (камера минус цель) к `after`; `null` - направление прежнее. */
export const viewTurn = (before: THREE.Vector3, after: THREE.Vector3): THREE.Quaternion | null => {
  if (before.lengthSq() < 1e-18 || after.lengthSq() < 1e-18) return null;
  const look = (offset: THREE.Vector3): THREE.Quaternion =>
    new THREE.Quaternion().setFromRotationMatrix(
      new THREE.Matrix4().lookAt(offset, ORIGIN, WORLD_UP),
    );
  const from = look(before);
  const to = look(after);
  if (1 - Math.abs(from.dot(to)) < 1e-14) return null;
  return to.multiply(from.invert());
};

/** Сдвиг, который превращает поворот `turn` вокруг `target` в поворот вокруг `pivot`. */
export const pivotShift = (
  turn: THREE.Quaternion,
  target: THREE.Vector3,
  pivot: THREE.Vector3,
): THREE.Vector3 => {
  const arm = pivot.clone().sub(target);
  return arm.clone().sub(arm.applyQuaternion(turn));
};

export interface ICameraRange {
  /** Ближняя плоскость общего вида, м. */
  readonly near: number;
  /** Дальше этого камера не отъезжает, м. */
  readonly maxDistance: number;
  /** Радиус модели, м: от него зависит шаг приближения вплотную. */
  readonly radius: number;
}

/** Расстояние, с которого приближение идёт ровным шагом: доля модели, но не меньше 0,2 и не больше 1,5 м. */
export const steadyDistance = (radius: number): number =>
  THREE.MathUtils.clamp(radius * 0.03, 0.2, 1.5);

export interface ICameraNav {
  /** Точка вращения выбранного объекта; `null` - вращать вокруг центра взгляда. */
  setPivot: (point: THREE.Vector3 | null) => void;
  /** Пределы камеры под размер модели: при вписывании и смене модели. */
  setRange: (range: ICameraRange) => void;
  dispose: () => void;
}

export const attachCameraNav = (options: IPivotOrbitOptions): ICameraNav => {
  const { camera, controls, dom, pickPoint, onChange } = options;
  const orbit = attachPivotOrbit(options);
  controls.zoomSpeed = ZOOM_SPEED;
  controls.minDistance = 0;

  let pivot: THREE.Vector3 | null = null;
  let nearBase = camera.near;
  let steady = steadyDistance(0);
  let dragging = false;

  const distance = (): number => camera.position.distanceTo(controls.target);

  /** Поставить цель на луч взгляда на расстоянии `value`; камера и направление не меняются. */
  const setDistance = (value: number): void => {
    const direction = controls.target.clone().sub(camera.position);
    if (direction.lengthSq() < 1e-18) camera.getWorldDirection(direction);
    controls.target
      .copy(camera.position)
      .addScaledVector(
        direction.normalize(),
        THREE.MathUtils.clamp(value, steady, Math.max(steady, controls.maxDistance)),
      );
  };

  const syncNear = (): void => {
    const nearest = pivot === null ? distance() : Math.min(distance(), pivotDistance());
    const next = Math.min(nearBase, Math.max(NEAR_MIN, nearest * NEAR_SHARE));
    if (Math.abs(next - camera.near) <= camera.near * NEAR_HYSTERESIS && next !== nearBase) return;
    if (next === camera.near) return;
    camera.near = next;
    camera.updateProjectionMatrix();
  };

  function pivotDistance(): number {
    return pivot === null ? Infinity : camera.position.distanceTo(pivot);
  }

  /** Точка вращения перед камерой: цель приближения, когда под курсором пусто. */
  const pivotAhead = (): boolean =>
    pivot !== null &&
    pivot.clone().sub(camera.position).dot(controls.target.clone().sub(camera.position)) > 0;

  let picked = { x: NaN, y: NaN, until: -Infinity };
  /** Поставить цель на глубину того, что под курсором. `closer` - приближение. */
  const aimAt = (x: number, y: number, closer: boolean): void => {
    const started = performance.now();
    const same = Math.hypot(x - picked.x, y - picked.y) <= PICK_MOVE_PX;
    let goal = distance();
    if (!same || started >= picked.until) {
      const point = pickPoint(x, y);
      const spent = performance.now() - started;
      picked = { x, y, until: started + spent + Math.max(PICK_MS, spent * PICK_SHARE) };
      const depth =
        point !== null ? camera.position.distanceTo(point) : pivotAhead() ? pivotDistance() : goal;
      // При отдалении стена у самого курсора не должна укорачивать шаг.
      goal = closer ? depth : Math.max(goal, depth);
    }
    setDistance(goal);
  };

  const onWheel = (event: WheelEvent): void => {
    if (!controls.enabled || !controls.enableZoom || event.deltaY === 0) return;
    aimAt(event.clientX, event.clientY, event.deltaY < 0);
  };

  // Щипок: цель ставится под середину между пальцами, когда касается второй.
  const touches = new Map<number, { x: number; y: number }>();
  const onTouchDown = (event: PointerEvent): void => {
    if (event.pointerType !== 'touch') return;
    touches.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (touches.size !== 2) return;
    const [a, b] = [...touches.values()];
    if (a && b) aimAt((a.x + b.x) / 2, (a.y + b.y) / 2, true);
  };
  const onTouchEnd = (event: PointerEvent): void => {
    touches.delete(event.pointerId);
  };

  const update = controls.update.bind(controls);
  controls.update = (deltaTime?: number | null): boolean => {
    const before = camera.position.clone().sub(controls.target);
    const target = controls.target.clone();
    const changed = update(deltaTime ?? null);
    const turn =
      pivot === null ? null : viewTurn(before, camera.position.clone().sub(controls.target));
    if (pivot !== null && turn !== null) {
      const shift = pivotShift(turn, target, pivot);
      camera.position.add(shift);
      controls.target.add(shift);
      if (dragging) orbit.showMarker(pivot);
    }
    if (distance() < steady * (1 - 1e-6)) setDistance(steady);
    syncNear();
    camera.updateMatrixWorld();
    return changed || turn !== null;
  };

  const onStart = (): void => {
    dragging = true;
  };
  const onEnd = (): void => {
    dragging = false;
    orbit.hideMarker();
    onChange();
  };

  // Фаза захвата: цель должна встать на место до обработчиков самого `OrbitControls`.
  dom.addEventListener('wheel', onWheel, { capture: true, passive: true });
  dom.addEventListener('pointerdown', onTouchDown, true);
  dom.addEventListener('pointerup', onTouchEnd);
  dom.addEventListener('pointercancel', onTouchEnd);
  controls.addEventListener('start', onStart);
  controls.addEventListener('end', onEnd);

  return {
    setPivot: (point) => {
      pivot = point === null ? null : point.clone();
      if (pivot === null) orbit.hideMarker();
    },
    setRange: (range) => {
      nearBase = range.near;
      steady = Math.min(steadyDistance(range.radius), range.maxDistance);
      controls.maxDistance = range.maxDistance;
      camera.near = range.near;
      camera.updateProjectionMatrix();
    },
    dispose: () => {
      controls.update = update;
      dom.removeEventListener('wheel', onWheel, true);
      dom.removeEventListener('pointerdown', onTouchDown, true);
      dom.removeEventListener('pointerup', onTouchEnd);
      dom.removeEventListener('pointercancel', onTouchEnd);
      controls.removeEventListener('start', onStart);
      controls.removeEventListener('end', onEnd);
      orbit.dispose();
    },
  };
};
