import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';

import { createArLayer, lookTint } from './building-kinds';
import { createElementHighlight, elementAtHits } from './building-viewer-element';
import { isEffectivelyVisible, mepPickOf } from './floor3d-mep-pick';
import { fitDistance, floorBottom, viewerBounds, type ScenePlan } from './building-viewer-geometry';
import { visibleMeshes, type IFloorEntry, type Part } from './building-viewer-floor';
import { createFloorReconciler } from './building-viewer-reconcile';
import {
  HOVER_TINT,
  MASK_BEAM_COLOR,
  readBuildingViewerColors,
  REVIEW_TINT_SHARE,
  REVIEW_TONE,
  SELECTED_TINT,
  type IBuildingViewerColors,
  type SlabTone,
} from './building-viewer-colors';
import { createGroupLabels } from './building-viewer-labels';
import { createViewerRuler } from './building-viewer-ruler';
import { captureScene, snapshotCamera } from './building-viewer-snapshot';
import { attachCameraNav } from './camera-nav';

/**
 * Рендер просмотрщика объекта: перспективная камера и `OrbitControls` вокруг здания из настоящих
 * стен всех этажей. Кадр строится по требованию (смена камеры, размера, стиля, модели), постоянного
 * цикла нет; инерция - только пока идёт движение и если не включён `prefers-reduced-motion`.
 * Все ресурсы освобождаются в `dispose`. Модуль грузится вместе с просмотрщиком: `three` не попадает
 * в чанк страницы.
 *
 * Выбор - этаж целиком: щелчок по другому этажу выбирает его, по уже выбранному или в пустоту -
 * снимает выбор. Конструкции выбираются в детальном 3D этажа. С `onSelectElement` (маски КР листа)
 * щелчок вместо этажа отдаёт элемент.
 *
 * С `calc` щелчок сначала идёт по телам расчётов: объект ближе конструкций (или стены скрыты) выбирается
 * вместо этажа. Щелчок мимо расчётов снимает выбор объекта, и только потом действует на этаж.
 */

/** Выбор объектов расчётов щелчком (ADR-0087). */
export interface IBuildingCalcPicking {
  readonly targets: () => readonly THREE.Object3D[];
  readonly hasSelection: () => boolean;
  /** Попадание в тело расчёта; `null` - снять выбор объекта. */
  readonly onPick: (hit: THREE.Intersection | null) => void;
  /** Тонкая линия под курсором: важнее точного попадания в лоток или щит. */
  readonly thin?: (aim: ICalcThinAim) => ICalcThinHit | null;
}

export interface ICalcThinAim {
  readonly camera: THREE.PerspectiveCamera;
  readonly width: number;
  readonly height: number;
  readonly x: number;
  readonly y: number;
  /** Точка закрыта непрозрачной стеной или плитой. */
  readonly hidden: (point: THREE.Vector3) => boolean;
  readonly exact: (targets: readonly THREE.Object3D[], far: number) => THREE.Intersection | null;
}

export interface ICalcThinHit {
  readonly point: THREE.Vector3;
  readonly select: () => void;
}

export interface IBuildingViewerOptions {
  readonly reducedMotion: boolean;
  /** Наведение (только мышь): ключ этажа или `null`; точка - от угла холста. */
  readonly onHover: (key: string | null, anchor: { x: number; y: number } | null) => void;
  /**
   * Щелчок или касание (не перетаскивание): ключ другого этажа - выбрать его; `null` - выбор снят
   * повторным щелчком по выбранному этажу или щелчком в пустоту.
   */
  readonly onSelect: (key: string | null) => void;
  /** Двойной щелчок или двойное касание по этажу. */
  readonly onOpenDetail: (key: string) => void;
  /** Выбор элемента вместо этажа: id под щелчком или `null` (пустота, элемент без id). */
  readonly onSelectElement?: (id: string | null) => void;
  readonly calc?: IBuildingCalcPicking;
}

export interface IBuildingViewer {
  /** Показать модель; прежняя освобождается. Камера вписывается, когда набор этажей сменился. */
  setPlan: (plan: ScenePlan | null, colors: IBuildingViewerColors) => void;
  /** Новые цвета темы без пересборки модели и без сдвига камеры. */
  setColors: (colors: IBuildingViewerColors) => void;
  /** Выбранный этаж (акцент) и наведённый (подсветка); остальные этажи при выборе приглушаются. */
  setStyle: (selectedKey: string | null, hoverKey: string | null) => void;
  setExploded: (exploded: boolean) => void;
  /** «Рентген»: стен нет, плиты едва видны, расчёты видны насквозь; камера не двигается. */
  setWallsHidden: (hidden: boolean) => void;
  /** Замер: щелчок ставит точку вместо выбора этажа; выключение убирает замер. */
  setMeasuring: (measuring: boolean) => void;
  /** Подсветить элемент по id без пересборки модели; нет в модели или `null` - без подсветки. */
  setElement: (id: string | null) => void;
  /**
   * Группы расчётов TENDER по ключу этажа (ADR-0051): становятся дочерними группе этажа и двигаются с ним
   * при разнесении; владелец групп освобождает их сам. `null` - слоя нет.
   */
  setCalcGroups: (groups: ReadonlyMap<string, THREE.Object3D> | null) => void;
  /** Правка материалов или тел расчётов вне `setCalcGroups`: «рентген» применяется заново, кадр строится. */
  updateCalc: (change: () => void) => void;
  /** Выбор объекта расчёта сменился: выбранный не щелчком (из панели) вращается вокруг своей середины. */
  setPivotObject: (box: THREE.Box3 | null) => void;
  /** Здание целиком в кадре, направление взгляда сохраняется. */
  fit: () => void;
  /**
   * Картинка модели в стандартном ракурсе на прозрачном фоне: без выделения, замера, расчётов и
   * разнесения. Вид на экране не меняется. `null` - снимать нечего.
   */
  snapshot: () => Promise<Blob | null>;
  dispose: () => void;
}

const FOV_DEG = 40;
/** Тонкие трубы мельче пикселя: мимо точного луча ищем по кольцу этого радиуса, px. */
const CALC_RING_PX = 5;
const CALC_RING = Array.from({ length: 8 }, (_, i) => [
  Math.cos((i * Math.PI) / 4) * CALC_RING_PX,
  Math.sin((i * Math.PI) / 4) * CALC_RING_PX,
]);
/** Порог, после которого нажатие считается перетаскиванием, px. */
const CLICK_SLOP_PX = 6;
/** Линия на самой поверхности стены не считается спрятанной, м. */
const OCCLUSION_SLACK_M = 0.05;
const DOUBLE_TAP_MS = 350;
/** Сколько ждать из React выбор, вызванный щелчком. */
const CLICK_ECHO_MS = 2000;
/** Разнесение этажей идёт не дольше 250 мс. */
const EXPLODE_MS = 220;
/** Камера не опускается ниже горизонта цели: под землю не уйти. */
const MAX_POLAR = Math.PI / 2 - 0.03;
/** Изометрия по умолчанию: с юга (+Z сцены) и сверху, как «лист». */
const START_DIRECTION = new THREE.Vector3(0.7, 0.8, 1).normalize();
/** Непрозрачность плит и стен здания, не поставленного на объект. */
const GHOST_OPACITY = 0.28;
/** Стекло окна с принятой высотой и стекло-кандидат (бледнее): как в 3D этажа. */
const GLASS_OPACITY = 0.5;
const GLASS_CANDIDATE_OPACITY = 0.22;
/** Доля белого в цвете подоконной части и перемычки относительно кладки: как в 3D этажа. */
const SILL_LIGHTEN = 0.4;
const WHITE = new THREE.Color('white');
/** Плиты при скрытых стенах: едва видны, чтобы не закрывать линии расчётов, но читать этажи. */
const XRAY_SLAB_OPACITY = 0.12;
const XRAY_SLAB_HOVER_OPACITY = 0.25;
const XRAY_SLAB_SELECTED_OPACITY = 0.35;
/** Расчёты рисуются после плит (у них порядок 0). */
const XRAY_CALC_RENDER_ORDER = 1;
/** Всё, что не плита: при скрытых стенах не показывается. */
const NON_SLAB_PARTS: Readonly<Record<Exclude<Part, SlabTone>, true>> = {
  monolith: true,
  beam: true,
  masonry: true,
  sill: true,
  glass: true,
  glassCandidate: true,
  volume: true,
  interval: true,
  estimate: true,
  edited: true,
  addition: true,
  disputed: true,
  stairGap: true,
};

/** Разнесение этажей: коэффициент, цель камеры и расстояние плывут от прежних значений к новым. */
interface IExplodeAnim {
  readonly from: number;
  readonly to: number;
  readonly start: number;
  readonly fromTarget: THREE.Vector3;
  readonly toTarget: THREE.Vector3;
  readonly fromDistance: number;
  readonly toDistance: number;
}

export const createBuildingViewer = (
  host: HTMLElement,
  options: IBuildingViewerOptions,
): IBuildingViewer => {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.setClearColor(0x000000, 0);
  const dom = renderer.domElement;
  dom.className = 'block h-full w-full touch-none';
  host.appendChild(dom);

  const scene = new THREE.Scene();
  scene.add(new THREE.AmbientLight(0xffffff, 1.5));
  const sun = new THREE.DirectionalLight(0xffffff, 2);
  sun.position.set(1, 2, 1.5);
  scene.add(sun);
  const root = new THREE.Group();
  scene.add(root);

  const camera = new THREE.PerspectiveCamera(FOV_DEG, 1, 0.1, 1000);
  camera.position.copy(START_DIRECTION).multiplyScalar(10);
  const controls = new OrbitControls(camera, dom);
  controls.enableDamping = !options.reducedMotion;
  controls.screenSpacePanning = true;
  controls.maxPolarAngle = MAX_POLAR;

  let plan: ScenePlan | null = null;
  let entries: IFloorEntry[] = [];
  let pickTargets: THREE.Object3D[] = [];
  /** Части этажей, не выключенные в слоях: «рентген» прячет стены только из них. */
  let shown: ReadonlySet<THREE.Object3D> = new Set();
  let colors: IBuildingViewerColors = readBuildingViewerColors();
  let selectedKey: string | null = null;
  let hoverKey: string | null = null;
  let exploded = false;
  let wallsHidden = false;
  let factor = 0;
  let anim: IExplodeAnim | null = null;
  let signature = '';
  let groundY = -Infinity;
  let calcGroups: ReadonlyMap<string, THREE.Object3D> | null = null;
  // Что изменено у расчётов ради «рентгена»: только это и возвращается обратно.
  const xrayOrders = new Map<THREE.Object3D, number>();
  const xrayMaterials = new Set<THREE.Material>();

  let disposed = false;
  let frame = 0;
  const labels = createGroupLabels(host);
  const ruler = createViewerRuler(host, dom, scene, camera);
  let measuring = false;
  const scratch = new THREE.Color();
  const accentColor = new THREE.Color();

  const applyOffsets = (): void => {
    for (const entry of entries) entry.group.position.y = entry.offset * factor;
    root.updateMatrixWorld(true);
  };

  const render = (): void => {
    frame = 0;
    if (disposed) return;
    if (anim !== null) {
      const t = Math.min(1, (performance.now() - anim.start) / EXPLODE_MS);
      const eased = 1 - (1 - t) * (1 - t);
      factor = anim.from + (anim.to - anim.from) * eased;
      applyOffsets();
      // Камера плывёт вместе с этажами: направление взгляда прежнее, центр и расстояние - к новым.
      const direction = camera.position.clone().sub(controls.target).normalize();
      controls.target.lerpVectors(anim.fromTarget, anim.toTarget, eased);
      const distance = anim.fromDistance + (anim.toDistance - anim.fromDistance) * eased;
      camera.position.copy(controls.target).addScaledVector(direction, distance);
      if (t >= 1) anim = null;
    }
    const moving = controls.update();
    renderer.render(scene, camera);
    labels.update(camera, host.clientWidth, host.clientHeight, (key) => {
      const entry = entries.find((item) => item.key === key);
      return entry === undefined ? 0 : entry.offset * factor;
    });
    ruler.update(host.clientWidth, host.clientHeight);
    if (moving || anim !== null) requestRender();
  };
  function requestRender(): void {
    if (disposed || frame !== 0) return;
    frame = requestAnimationFrame(render);
  }
  controls.addEventListener('change', () => {
    // Панорама не уводит вид под здание. Одна цель ниже низа не мешает: при приближении она уходит вперёд.
    const highest = Math.max(controls.target.y, camera.position.y);
    if (highest < groundY) {
      const lift = groundY - highest;
      controls.target.y += lift;
      camera.position.y += lift;
    }
    requestRender();
  });

  /** Расстояние камеры и цель для здания в заданном состоянии разнесения. */
  const framing = (
    isExploded: boolean,
  ): { target: THREE.Vector3; distance: number; radius: number } | null => {
    if (plan === null) return null;
    const bounds = viewerBounds(plan, isExploded);
    // У площадки изменение пропорций учитывает resize. Между сменой плана и
    // ResizeObserver размеры DOM могут уже измениться, а проекция камеры ещё нет.
    const aspect = plan.siteModel
      ? camera.aspect
      : Math.max(1, host.clientWidth) / Math.max(1, host.clientHeight);
    return {
      target: new THREE.Vector3(...bounds.center),
      distance: fitDistance(bounds.radius, FOV_DEG, aspect),
      radius: bounds.radius,
    };
  };

  const limitCamera = (distance: number, radius: number): void => {
    camera.far = (distance + radius) * 10;
    nav.setRange({ near: Math.max(0.05, distance * 0.01), maxDistance: distance * 6, radius });
  };

  const fit = (direction: THREE.Vector3 | null): void => {
    const frameInfo = framing(exploded);
    if (frameInfo === null) return;
    anim = null;
    const look = direction ?? camera.position.clone().sub(controls.target).normalize();
    limitCamera(frameInfo.distance, frameInfo.radius);
    controls.target.copy(frameInfo.target);
    camera.position.copy(frameInfo.target).addScaledVector(look, frameInfo.distance);
    camera.lookAt(frameInfo.target);
    controls.update();
    requestRender();
  };

  const resize = (): void => {
    const width = Math.max(1, host.clientWidth);
    const height = Math.max(1, host.clientHeight);
    renderer.setSize(width, height, false);
    const previousAspect = camera.aspect;
    camera.aspect = width / height;
    if (plan !== null && previousAspect !== camera.aspect) {
      // Нижняя панель или план рядом меняют форму области: сохраняем ракурс и относительный зум.
      const ratio =
        fitDistance(1, FOV_DEG, camera.aspect) / fitDistance(1, FOV_DEG, previousAspect);
      camera.position.sub(controls.target).multiplyScalar(ratio).add(controls.target);
      if (anim) {
        anim = {
          ...anim,
          fromDistance: anim.fromDistance * ratio,
          toDistance: anim.toDistance * ratio,
        };
      }
      const bounds = framing(exploded);
      if (bounds) limitCamera(bounds.distance, bounds.radius);
    }
    camera.updateProjectionMatrix();
    requestRender();
  };
  const observer = new ResizeObserver(resize);
  observer.observe(host);
  resize();

  const attachCalc = (): void => {
    for (const entry of entries) {
      const group = calcGroups?.get(entry.key);
      if (group !== undefined && group.parent !== entry.group) entry.group.add(group);
    }
  };

  /** Вернуть расчётам прежний вид; оставшиеся в сцене (`kept`) не трогаются. */
  const restoreCalc = (kept: ReadonlySet<unknown> = new Set()): void => {
    for (const [object, order] of xrayOrders) {
      if (kept.has(object)) continue;
      object.renderOrder = order;
      xrayOrders.delete(object);
    }
    for (const material of xrayMaterials) {
      if (kept.has(material)) continue;
      material.transparent = false;
      material.needsUpdate = true;
      xrayMaterials.delete(material);
    }
  };

  /** Объекты и материалы групп: по ним видно, что осталось в сцене после смены расчётов. */
  const contentsOf = (groups: ReadonlyMap<string, THREE.Object3D> | null): Set<unknown> => {
    const kept = new Set<unknown>();
    for (const group of groups?.values() ?? []) {
      group.traverse((object) => {
        kept.add(object);
        if (!(object instanceof THREE.Mesh || object instanceof THREE.Line)) return;
        const own: THREE.Material | THREE.Material[] = object.material;
        for (const material of Array.isArray(own) ? own : [own]) kept.add(material);
      });
    }
    return kept;
  };

  // Прозрачные объекты рисуются после непрозрачных: непрозрачные материалы расчётов переводятся туда же,
  // иначе плиты легли бы поверх линий и приглушили их цвет.
  const revealCalc = (): void => {
    if (!wallsHidden) return;
    for (const group of calcGroups?.values() ?? []) {
      group.traverse((object) => {
        if (!xrayOrders.has(object)) xrayOrders.set(object, object.renderOrder);
        // Больший порядок сохраняется: изоляция остаётся после труб.
        object.renderOrder = Math.max(object.renderOrder, XRAY_CALC_RENDER_ORDER);
        if (!(object instanceof THREE.Mesh || object instanceof THREE.Line)) return;
        const own: THREE.Material | THREE.Material[] = object.material;
        for (const material of Array.isArray(own) ? own : [own]) {
          if (material.transparent) continue;
          material.transparent = true;
          material.needsUpdate = true;
          xrayMaterials.add(material);
        }
      });
    }
  };

  const reconcile = createFloorReconciler(root);
  const ar = createArLayer();

  let elementId: string | null = null;
  const highlight = createElementHighlight();
  const drawElement = (): void => highlight.draw(entries, elementId, colors.picked);

  /** Снимок для главной - в обычных цветах: легенды «На проверке» рядом с ним нет. */
  let paintReview = true;
  const applyStyle = (): void => {
    accentColor.set(colors.accent);
    ruler.setColor(colors.accent);
    const dimOthers = selectedKey !== null;
    for (const entry of entries) {
      const selected = entry.key === selectedKey;
      const hovered = !selected && entry.key === hoverKey;
      const dimmed = dimOthers && !selected;
      const ghost = entry.ghost && !selected ? GHOST_OPACITY : 1;
      const limit = Math.min(ghost, dimmed ? 0.3 : 1);
      const review = paintReview && plan?.reviewKeys?.has(entry.key) === true;
      const tintShare = review ? REVIEW_TINT_SHARE : 1;
      ar.style(entry.key, colors, {
        tint: lookTint(selected, hovered),
        limit: hovered && limit < 1 ? 0.6 : limit,
      });
      ar.show(entry.key, !wallsHidden);
      for (const [part, mesh] of entry.meshes) {
        const base = review
          ? colors[REVIEW_TONE]
          : part === 'beam'
            ? MASK_BEAM_COLOR
            : part === 'interval'
              ? colors.disputed
              : part === 'volume'
                ? colors.muted
                : part === 'sill'
                  ? colors.masonry
                  : colors[part === 'glassCandidate' ? 'glass' : part];
        scratch.set(base);
        if (part === 'sill' && !review) scratch.lerp(WHITE, SILL_LIGHTEN);
        const probe =
          part === 'stairGap' ||
          part === 'addition' ||
          part === 'disputed' ||
          part === 'thickening' ||
          part === 'estimate' ||
          part === 'edited';
        if (selected && !probe) scratch.lerp(accentColor, SELECTED_TINT * tintShare);
        else if (hovered && !probe) scratch.lerp(accentColor, HOVER_TINT * tintShare);
        mesh.material.color.copy(scratch);
        let opacity =
          part === 'glass'
            ? GLASS_OPACITY
            : part === 'glassCandidate'
              ? GLASS_CANDIDATE_OPACITY
              : 1;
        // На схеме с балками оставляем видимыми контур плиты и конструкции под ней.
        if (part === 'slab' && entry.meshes.has('beam') && !plan?.siteModel) opacity = 0.22;
        else if (part === 'interval') opacity = selected || hovered ? 0.5 : dimmed ? 0.08 : 0.3;
        else if (part === 'estimate') opacity = dimmed ? 0.2 : selected || hovered ? 0.85 : 0.58;
        else if (part === 'volume')
          opacity = selected ? 0.3 : hovered ? 0.35 : dimmed ? 0.05 : 0.12;
        else if (dimmed) opacity = Math.min(opacity, hovered ? 0.6 : 0.3);
        // Здание не поставлено на объект: его место условное, поэтому оно полупрозрачное.
        if (entry.ghost && !selected && part !== 'volume')
          opacity = Math.min(opacity, hovered ? 0.6 : GHOST_OPACITY);
        const slab = !(part in NON_SLAB_PARTS);
        mesh.visible = shown.has(mesh) && (!wallsHidden || slab);
        if (wallsHidden && slab)
          opacity = selected
            ? XRAY_SLAB_SELECTED_OPACITY
            : hovered
              ? XRAY_SLAB_HOVER_OPACITY
              : XRAY_SLAB_OPACITY;
        mesh.material.opacity = opacity;
        // Смена прозрачности меняет вариант шейдера (OPAQUE): без `needsUpdate` он не перекомпилируется.
        if (mesh.material.transparent !== opacity < 1) {
          mesh.material.transparent = opacity < 1;
          mesh.material.needsUpdate = true;
        }
        mesh.material.depthWrite = part === 'volume' ? false : opacity >= 1;
      }
    }
    requestRender();
  };

  // Выбор мышью: луч по мешам этажей -> ключ этажа.
  const raycaster = new THREE.Raycaster();
  const ndc = new THREE.Vector2();
  /** Навести луч на точку окна; `false` - у холста нет размеров. */
  const aim = (clientX: number, clientY: number): boolean => {
    const rect = dom.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return false;
    ndc.set(
      ((clientX - rect.left) / rect.width) * 2 - 1,
      -((clientY - rect.top) / rect.height) * 2 + 1,
    );
    root.updateMatrixWorld(true);
    raycaster.setFromCamera(ndc, camera);
    return true;
  };
  const rayHits = (clientX: number, clientY: number): THREE.Intersection[] => {
    if (pickTargets.length === 0 || !aim(clientX, clientY)) return [];
    // `Raycaster` не смотрит на `visible`: скрытые стены убираются из целей здесь.
    const targets = pickTargets.filter((target) => target.visible);
    return raycaster.intersectObjects(targets, false);
  };
  const rayHit = (clientX: number, clientY: number): THREE.Intersection | null =>
    rayHits(clientX, clientY)[0] ?? null;
  /** Ближайшее видимое под точкой; при скрытых стенах тело расчёта важнее едва видной плиты. */
  const surfaceAt = (clientX: number, clientY: number): THREE.Vector3 | null => {
    const wall = rayHit(clientX, clientY);
    const targets = options.calc?.targets().filter(isEffectivelyVisible) ?? [];
    const body =
      targets.length > 0 && aim(clientX, clientY)
        ? raycaster.intersectObjects(targets, false)[0]
        : undefined;
    if (body && (wall === null || wallsHidden || body.distance <= wall.distance)) return body.point;
    return wall?.point ?? null;
  };
  const nav = attachCameraNav({
    camera,
    controls,
    dom,
    scene,
    pickPoint: surfaceAt,
    markerColor: () => colors.accent,
    onChange: requestRender,
  });
  /** Точка вращения поставлена щелчком: выбор, который придёт следом из React, её не переносит. */
  let clickedAt = -Infinity;
  const pivotAtClick = (point: THREE.Vector3 | null): void => {
    nav.setPivot(point);
    clickedAt = point === null ? -Infinity : performance.now();
  };
  const takeClick = (): boolean => {
    const fresh = performance.now() - clickedAt < CLICK_ECHO_MS;
    clickedAt = -Infinity;
    return fresh;
  };
  const pickAt = (clientX: number, clientY: number): string | null => {
    const key: unknown = rayHit(clientX, clientY)?.object.userData.floorKey;
    return typeof key === 'string' ? key : null;
  };

  /** Тело расчёта под точкой: ближе конструкций, а при скрытых стенах - любое. */
  const bodyAt = (
    targets: THREE.Object3D[],
    x: number,
    y: number,
    far = Infinity,
  ): THREE.Intersection | null => {
    const wall = wallsHidden ? Infinity : (rayHit(x, y)?.distance ?? Infinity);
    if (!aim(x, y)) return null;
    raycaster.far = far;
    const hit = raycaster.intersectObjects(targets, false).find((item) => mepPickOf(item));
    raycaster.far = Infinity;
    return hit !== undefined && hit.distance <= wall ? hit : null;
  };
  const calcHitAt = (clientX: number, clientY: number): THREE.Intersection | null => {
    const targets = options.calc?.targets().filter(isEffectivelyVisible) ?? [];
    if (targets.length === 0) return null;
    const exact = bodyAt(targets, clientX, clientY);
    if (exact !== null) return exact;
    let best: THREE.Intersection | null = null;
    for (const [dx = 0, dy = 0] of CALC_RING) {
      const hit = bodyAt(targets, clientX + dx, clientY + dy);
      if (hit !== null && (best === null || hit.distance < best.distance)) best = hit;
    }
    return best;
  };

  /** Стены и плиты непрозрачны - линию за ними щелчком не выбрать. */
  const hiddenBehind = (point: THREE.Vector3): boolean => {
    if (wallsHidden) return false;
    const direction = point.clone().sub(camera.position);
    const distance = direction.length();
    raycaster.set(camera.position, direction.normalize());
    const opaque = pickTargets.filter(
      (target) =>
        target.visible &&
        target instanceof THREE.Mesh &&
        !(target.material as THREE.Material).transparent,
    );
    const wall = raycaster.intersectObjects(opaque, false)[0];
    return wall !== undefined && wall.distance < distance - OCCLUSION_SLACK_M;
  };
  const thinAt = (clientX: number, clientY: number): ICalcThinHit | null => {
    const rect = dom.getBoundingClientRect();
    if (options.calc?.thin === undefined || rect.width === 0 || rect.height === 0) return null;
    camera.updateMatrixWorld();
    root.updateMatrixWorld(true);
    return options.calc.thin({
      camera,
      width: rect.width,
      height: rect.height,
      x: clientX - rect.left,
      y: clientY - rect.top,
      hidden: hiddenBehind,
      exact: (targets, far) => bodyAt(targets.filter(isEffectivelyVisible), clientX, clientY, far),
    });
  };

  const floorCentre = (key: string): THREE.Vector3 | null => {
    const box = new THREE.Box3();
    root.updateMatrixWorld(true);
    for (const mesh of entries.find((entry) => entry.key === key)?.meshes.values() ?? [])
      if (mesh.visible) box.expandByObject(mesh);
    return box.isEmpty() ? null : box.getCenter(new THREE.Vector3());
  };

  let down: { x: number; y: number; moved: boolean } | null = null;
  let lastTap: { target: string; at: number } | null = null;
  let hoverFrame = 0;
  let hoverPoint: { x: number; y: number } | null = null;
  const flushHover = (): void => {
    hoverFrame = 0;
    const point = hoverPoint;
    if (disposed || point === null || down !== null) return;
    const key = pickAt(point.x, point.y);
    const rect = dom.getBoundingClientRect();
    options.onHover(key, key === null ? null : { x: point.x - rect.left, y: point.y - rect.top });
  };
  const onDown = (event: PointerEvent): void => {
    options.onHover(null, null);
    down = event.button === 0 ? { x: event.clientX, y: event.clientY, moved: false } : null;
  };
  const onMove = (event: PointerEvent): void => {
    if (down !== null) {
      if (Math.hypot(event.clientX - down.x, event.clientY - down.y) > CLICK_SLOP_PX)
        down.moved = true;
      return;
    }
    if (event.pointerType === 'touch' || event.buttons !== 0 || measuring) return;
    hoverPoint = { x: event.clientX, y: event.clientY };
    if (hoverFrame === 0) hoverFrame = requestAnimationFrame(flushHover);
  };
  const onUp = (event: PointerEvent): void => {
    const start = down;
    down = null;
    if (start === null || start.moved) return;
    if (measuring) {
      // Замер и по сетям: иначе точка молча легла бы на плиту за лотком.
      const hit = calcHitAt(event.clientX, event.clientY) ?? rayHit(event.clientX, event.clientY);
      ruler.tap(hit, event.clientX, event.clientY);
      requestRender();
      return;
    }
    if (options.onSelectElement) {
      const hits = rayHits(event.clientX, event.clientY);
      const element = elementAtHits(hits, entries);
      pivotAtClick(element === null ? null : (hits[0]?.point ?? null));
      options.onSelectElement(element);
      return;
    }
    const thin = thinAt(event.clientX, event.clientY);
    if (thin !== null) {
      lastTap = null;
      pivotAtClick(thin.point);
      thin.select();
      return;
    }
    const calcHit = calcHitAt(event.clientX, event.clientY);
    if (calcHit !== null) {
      lastTap = null;
      pivotAtClick(calcHit.point);
      options.calc?.onPick(calcHit);
      return;
    }
    const key = pickAt(event.clientX, event.clientY);
    const point = key === null ? null : (rayHit(event.clientX, event.clientY)?.point ?? null);
    if (options.calc?.hasSelection()) {
      // Сначала снимается объект расчёта, этаж - следующим щелчком.
      pivotAtClick(point);
      options.calc.onPick(null);
      if (key === null || key === selectedKey) {
        lastTap = key === null ? null : { target: key, at: performance.now() };
        return;
      }
    }
    if (key === null) {
      // Щелчок в пустоту снимает выбор этажа.
      lastTap = null;
      pivotAtClick(null);
      if (selectedKey !== null) options.onSelect(null);
      return;
    }
    const now = performance.now();
    if (lastTap !== null && lastTap.target === key && now - lastTap.at < DOUBLE_TAP_MS) {
      lastTap = null;
      options.onOpenDetail(key);
      return;
    }
    lastTap = { target: key, at: now };
    // Повторный щелчок по уже выбранному этажу снимает выбор.
    pivotAtClick(key === selectedKey ? null : point);
    options.onSelect(key === selectedKey ? null : key);
  };
  const onCancel = (): void => {
    down = null;
  };
  const onLeave = (): void => {
    hoverPoint = null;
    options.onHover(null, null);
  };
  dom.addEventListener('pointerdown', onDown);
  dom.addEventListener('pointermove', onMove);
  dom.addEventListener('pointerup', onUp);
  dom.addEventListener('pointercancel', onCancel);
  dom.addEventListener('pointerleave', onLeave);

  return {
    setPlan: (nextPlan, nextColors) => {
      if (disposed) return;
      highlight.clear();
      entries = reconcile(nextPlan);
      pickTargets = [
        ...entries.flatMap((entry) => visibleMeshes(entry, nextPlan?.hidden)),
        ...ar.set(nextPlan, entries),
      ];
      shown = new Set(pickTargets);
      colors = nextColors;
      plan = nextPlan;
      // Нижние грани доступны на площадке КР и на схеме с балками под плитой.
      controls.maxPolarAngle =
        nextPlan?.siteModel || nextPlan?.floors.some((f) => f.maskBeams?.length)
          ? Math.PI - 0.03
          : MAX_POLAR;
      labels.set((exploded ? nextPlan?.explodedLabels : undefined) ?? nextPlan?.labels ?? []);
      if (nextPlan === null) {
        anim = null;
        groundY = -Infinity;
        signature = '';
        requestRender();
        return;
      }
      const next =
        nextPlan.cameraKey ??
        JSON.stringify([nextPlan.floors.map((spec) => spec.key).sort(), nextPlan.startDirection]);
      if (next !== signature) factor = exploded ? 1 : 0;
      groundY = Math.min(...nextPlan.floors.map(floorBottom));
      attachCalc();
      applyOffsets();
      drawElement();
      applyStyle();
      // Камера вписывается только при смене набора этажей: обновление данных вид не сбрасывает.
      if (next !== signature) {
        signature = next;
        ruler.clear();
        fit(
          nextPlan.startDirection
            ? new THREE.Vector3(...nextPlan.startDirection).normalize()
            : START_DIRECTION,
        );
      }
    },
    setColors: (nextColors) => {
      colors = nextColors;
      drawElement();
      applyStyle();
    },
    setElement: (id) => {
      if (disposed || id === elementId) return;
      elementId = id;
      drawElement();
      requestRender();
    },
    setStyle: (nextSelected, nextHover) => {
      // Этаж выбран в списке или выбор снят не щелчком. Выбранный объект расчёта важнее этажа.
      if (nextSelected !== selectedKey && !options.calc?.hasSelection() && !takeClick())
        nav.setPivot(nextSelected === null ? null : floorCentre(nextSelected));
      selectedKey = nextSelected;
      hoverKey = nextHover;
      applyStyle();
    },
    setMeasuring: (next) => {
      if (disposed || next === measuring) return;
      measuring = next;
      if (!next) ruler.clear();
      requestRender();
    },
    setCalcGroups: (next) => {
      if (wallsHidden) restoreCalc(contentsOf(next));
      // Прежняя группа этажа остаётся на месте: каждая порция загрузки не перецепляет всю сцену.
      for (const [key, group] of calcGroups ?? []) {
        if (next?.get(key) !== group) group.removeFromParent();
      }
      calcGroups = next;
      attachCalc();
      revealCalc();
      requestRender();
    },
    updateCalc: (change) => {
      if (disposed) return;
      restoreCalc();
      change();
      revealCalc();
      requestRender();
    },
    setPivotObject: (box) => {
      if (disposed) return;
      const nothing = box === null && selectedKey === null;
      if (takeClick() && !nothing) return;
      if (box !== null && !box.isEmpty()) nav.setPivot(box.getCenter(new THREE.Vector3()));
      else nav.setPivot(selectedKey === null ? null : floorCentre(selectedKey));
    },
    setExploded: (next) => {
      if (next === exploded) return;
      exploded = next;
      if (plan?.explodedLabels) labels.set(next ? plan.explodedLabels : plan.labels);
      const to = framing(next);
      if (to === null || entries.length === 0) return;
      // Этажи разъезжаются: прежняя точка вращения уже не на объекте.
      nav.setPivot(null);
      limitCamera(to.distance, to.radius);
      if (options.reducedMotion) {
        factor = next ? 1 : 0;
        applyOffsets();
        fit(null);
        return;
      }
      anim = {
        from: factor,
        to: next ? 1 : 0,
        start: performance.now(),
        fromTarget: controls.target.clone(),
        toTarget: to.target,
        fromDistance: camera.position.distanceTo(controls.target),
        toDistance: to.distance,
      };
      requestRender();
    },
    setWallsHidden: (next) => {
      if (next === wallsHidden) return;
      wallsHidden = next;
      if (next) revealCalc();
      else restoreCalc();
      applyStyle();
    },
    fit: () => fit(null),
    snapshot: () => {
      // Потерянный WebGL отдал бы пустой кадр, и он заменил бы на главной настоящий.
      if (disposed || plan === null || anim !== null || renderer.getContext().isContextLost())
        return Promise.resolve(null);
      const before = { selectedKey, hoverKey, factor, wallsHidden };
      // Всё, что лежит поверх модели: замер, метка вращения, расчёты.
      const extras = [
        ...scene.children.filter((child) => child !== root && !(child instanceof THREE.Light)),
        ...(calcGroups?.values() ?? []),
      ].filter((child) => child.visible);
      try {
        for (const item of extras) item.visible = false;
        highlight.clear();
        selectedKey = null;
        hoverKey = null;
        factor = 0;
        wallsHidden = false;
        paintReview = false;
        applyOffsets();
        applyStyle();
        const box = new THREE.Box3();
        for (const entry of entries)
          for (const mesh of entry.meshes.values()) if (mesh.visible) box.expandByObject(mesh);
        if (box.isEmpty()) return Promise.resolve(null);
        const direction = plan.startDirection
          ? new THREE.Vector3(...plan.startDirection).normalize()
          : START_DIRECTION;
        return captureScene(renderer, scene, snapshotCamera(box, direction, FOV_DEG));
      } finally {
        ({ selectedKey, hoverKey, factor, wallsHidden } = before);
        paintReview = true;
        for (const item of extras) item.visible = true;
        applyOffsets();
        drawElement();
        applyStyle();
        // Смена размера очистила холст: кадр экрана возвращается в этой же задаче.
        renderer.render(scene, camera);
      }
    },
    dispose: () => {
      disposed = true;
      if (frame !== 0) cancelAnimationFrame(frame);
      if (hoverFrame !== 0) cancelAnimationFrame(hoverFrame);
      observer.disconnect();
      labels.dispose();
      ruler.dispose();
      dom.removeEventListener('pointerdown', onDown);
      dom.removeEventListener('pointermove', onMove);
      dom.removeEventListener('pointerup', onUp);
      dom.removeEventListener('pointercancel', onCancel);
      dom.removeEventListener('pointerleave', onLeave);
      nav.dispose();
      controls.dispose();
      highlight.clear();
      ar.clear();
      entries = reconcile(null);
      pickTargets = [];
      shown = new Set();
      plan = null;
      restoreCalc();
      calcGroups = null;
      renderer.dispose();
      renderer.forceContextLoss();
      dom.remove();
    },
  };
};
