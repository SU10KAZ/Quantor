import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { attachCameraNav, pivotShift, steadyDistance, viewTurn } from './camera-nav';

const WIDTH = 800;
const HEIGHT = 600;

/** Стенд: камера в 50 м по +Z смотрит в начало координат; поверхности - плоскости поперёк взгляда. */
const setup = (walls: readonly number[] = [], damping = false) => {
  const dom = document.createElement('div');
  Object.defineProperties(dom, {
    clientWidth: { value: WIDTH },
    clientHeight: { value: HEIGHT },
    setPointerCapture: { value: () => undefined },
    releasePointerCapture: { value: () => undefined },
    getBoundingClientRect: {
      value: () => ({ left: 0, top: 0, width: WIDTH, height: HEIGHT }) as DOMRect,
    },
  });
  document.body.append(dom);
  const camera = new THREE.PerspectiveCamera(45, WIDTH / HEIGHT, 0.5, 5000);
  camera.position.set(0, 0, 50);
  const controls = new OrbitControls(camera, dom);
  controls.enableDamping = damping;
  controls.screenSpacePanning = true;
  controls.update();
  const raycaster = new THREE.Raycaster();
  const pickPoint = vi.fn((x: number, y: number): THREE.Vector3 | null => {
    camera.updateMatrixWorld();
    raycaster.setFromCamera(new THREE.Vector2((x / WIDTH) * 2 - 1, -(y / HEIGHT) * 2 + 1), camera);
    const hits = walls
      .map((z) =>
        raycaster.ray.intersectPlane(
          new THREE.Plane(new THREE.Vector3(0, 0, 1), -z),
          new THREE.Vector3(),
        ),
      )
      .filter((hit): hit is THREE.Vector3 => hit !== null)
      .sort((a, b) => a.distanceTo(camera.position) - b.distanceTo(camera.position));
    return hits[0] ?? null;
  });
  const nav = attachCameraNav({
    camera,
    controls,
    dom,
    scene: new THREE.Scene(),
    pickPoint,
    markerColor: () => 'red',
    onChange: () => undefined,
  });
  nav.setRange({ near: 0.5, maxDistance: 300, radius: 40 });
  let clock = 0;
  vi.spyOn(performance, 'now').mockImplementation(() => clock);
  const wheel = (deltaY: number, x = WIDTH / 2, y = HEIGHT / 2): void => {
    clock += 200;
    dom.dispatchEvent(
      new WheelEvent('wheel', { deltaY, clientX: x, clientY: y, cancelable: true }),
    );
  };
  const drag = (dx: number, dy: number): void => {
    const at = (type: string, x: number, y: number, target: EventTarget = dom) =>
      target.dispatchEvent(
        new PointerEvent(type, {
          pointerId: 1,
          pointerType: 'mouse',
          button: 0,
          buttons: 1,
          clientX: x,
          clientY: y,
          bubbles: true,
        }),
      );
    at('pointerdown', 400, 300);
    at('pointermove', 400 + dx, 300 + dy);
    at('pointerup', 400 + dx, 300 + dy);
  };
  return { camera, controls, nav, pickPoint, wheel, drag };
};

/** Крутить колесо к себе, пока не дойдём; камера застряла - ошибка, а не вечный цикл. */
const wheelUntil = (done: () => boolean, wheel: (deltaY: number) => void): void => {
  for (let i = 0; i < 500 && !done(); i += 1) wheel(-100);
  if (!done()) throw new Error('камера не дошла');
};

/** Где точка на экране, доли экрана от -1 до 1. */
const onScreen = (camera: THREE.PerspectiveCamera, point: THREE.Vector3): THREE.Vector3 => {
  camera.updateMatrixWorld();
  return point.clone().project(camera);
};

afterEach(() => {
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

describe('поворот вокруг выбранной точки', () => {
  it('сдвиг переносит центр поворота из цели в точку', () => {
    const turn = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), 0.7);
    const target = new THREE.Vector3(1, 2, 3);
    const pivot = new THREE.Vector3(-4, 1, 6);
    const point = new THREE.Vector3(9, 5, -2);
    const aroundTarget = point.clone().sub(target).applyQuaternion(turn).add(target);
    const aroundPivot = point.clone().sub(pivot).applyQuaternion(turn).add(pivot);
    expect(aroundTarget.add(pivotShift(turn, target, pivot)).distanceTo(aroundPivot)).toBeCloseTo(
      0,
      9,
    );
  });

  it('направление прежнее - поворота нет', () => {
    const offset = new THREE.Vector3(1, 2, 3);
    expect(viewTurn(offset, offset.clone().multiplyScalar(0.4))).toBeNull();
  });

  it.each([false, true])(
    'перетаскивание держит выбранную точку на месте экрана, инерция %s',
    (damping) => {
      const { camera, controls, nav, drag } = setup([], damping);
      const pivot = new THREE.Vector3(6, -4, 10);
      nav.setPivot(pivot);
      const before = onScreen(camera, pivot);
      const distance = camera.position.distanceTo(pivot);
      const start = camera.position.clone();
      drag(120, -40);
      for (let i = 0; i < 40; i += 1) controls.update();
      expect(camera.position.distanceTo(start)).toBeGreaterThan(5);
      expect(camera.position.distanceTo(pivot)).toBeCloseTo(distance, 6);
      const after = onScreen(camera, pivot);
      expect(after.x).toBeCloseTo(before.x, 5);
      expect(after.y).toBeCloseTo(before.y, 5);
    },
  );

  it('без выбора вращается вокруг центра взгляда', () => {
    const { controls, nav, drag } = setup();
    nav.setPivot(new THREE.Vector3(6, 0, 0));
    nav.setPivot(null);
    drag(150, 0);
    expect(controls.target.length()).toBeCloseTo(0, 6);
  });
});

describe('приближение без остановки', () => {
  it('шаги не тают: камера доходит до поверхности и проходит сквозь неё', () => {
    const { camera, wheel } = setup([0]);
    const steps: number[] = [];
    for (let i = 0; i < 120; i += 1) {
      const before = camera.position.z;
      wheel(-100);
      steps.push(before - camera.position.z);
    }
    expect(Math.min(...steps)).toBeGreaterThan(0.05);
    expect(camera.position.z).toBeLessThan(-1);
  });

  it('за стеной шаг снова меряется до следующей поверхности', () => {
    const { camera, wheel } = setup([0, -40]);
    wheelUntil(() => camera.position.z <= 0, wheel);
    const before = camera.position.z;
    wheel(-100);
    expect(before - camera.position.z).toBeGreaterThan(2);
  });

  it('идёт по лучу курсора: точка под ним остаётся на месте экрана', () => {
    const { camera, wheel, pickPoint } = setup([0]);
    const point = pickPoint(600, 200)?.clone();
    if (!point) throw new Error('луч прошёл мимо');
    const before = onScreen(camera, point);
    for (let i = 0; i < 10; i += 1) wheel(-100, 600, 200);
    expect(camera.position.z).toBeLessThan(30);
    expect(onScreen(camera, point).x).toBeCloseTo(before.x, 5);
    expect(onScreen(camera, point).y).toBeCloseTo(before.y, 5);
  });

  it('под курсором пусто: приближается к выбранному объекту и тоже не встаёт', () => {
    const { camera, nav, wheel } = setup();
    nav.setPivot(new THREE.Vector3(0, 0, 40));
    wheel(-100);
    expect(50 - camera.position.z).toBeLessThan(1);
    for (let i = 0; i < 200; i += 1) wheel(-100);
    expect(camera.position.z).toBeLessThan(30);
  });

  it('отдаляется обратно и упирается в предел', () => {
    const { camera, controls, wheel } = setup([0]);
    for (let i = 0; i < 60; i += 1) wheel(-100);
    const near = camera.position.z;
    for (let i = 0; i < 200; i += 1) wheel(100);
    expect(camera.position.z).toBeGreaterThan(near + 50);
    expect(camera.position.distanceTo(controls.target)).toBeLessThanOrEqual(300 + 1e-6);
  });

  it('вплотную ближняя плоскость приближается, издали - прежняя', () => {
    const { camera, wheel } = setup([0]);
    wheelUntil(() => camera.position.z <= 1.5, wheel);
    expect(camera.near).toBeLessThan(0.05);
    for (let i = 0; i < 100; i += 1) wheel(100);
    expect(camera.near).toBe(0.5);
  });

  it('луч в модель пускается не на каждый щелчок колеса', () => {
    const { pickPoint, wheel } = setup([0]);
    pickPoint.mockClear();
    vi.spyOn(performance, 'now').mockReturnValue(1000);
    wheel(-100);
    wheel(-100);
    wheel(-100);
    expect(pickPoint).toHaveBeenCalledTimes(1);
  });
});

describe('ровный шаг', () => {
  it('растёт с моделью в пределах 0,2-1,5 м', () => {
    expect([1, 20, 500].map(steadyDistance)).toEqual([0.2, 0.6, 1.5]);
  });
});
