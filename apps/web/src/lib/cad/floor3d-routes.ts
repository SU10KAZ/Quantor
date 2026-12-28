import type { CadFloor3dRead, CalcProduct } from '@quantor/api-client';
import * as THREE from 'three';

import type { ITenderRef } from '@/lib/tender/info';

import { toScenePoint, type IFloor3dCenter } from './floor3d-geometry';
import {
  buildMepElements,
  createFittingLookup,
  mepElementGeometry,
  type IFloor3dMepElement,
  type IMepElements,
} from './floor3d-mep-elements';
import {
  MM_IN_M,
  axisBasis,
  mergeSolids,
  polylineSolids,
  routeSection,
  type RouteSection,
} from './floor3d-mep-geometry';
import {
  MEP_PICK_KEY,
  createMepHighlight,
  triangleCount,
  type IMepHighlight,
  type IMepPick,
  type IMepRoutePickData,
} from './floor3d-mep-pick';
import {
  contentBodies,
  createBudget,
  productBodies,
  productShape,
  type ProductMaterialKind,
} from './floor3d-product-bodies';
import { createProductMaterials, type ShellMode } from './floor3d-product-materials';
import type { IRouteContent, IRouteJoint } from './floor3d-products';
import { clipCountOf, clipStations, type IStation } from './floor3d-profiles';
import { readMepColors } from './mep-layers';

/**
 * Трассы механики в 3D-виде этажа (ADR-0036, ADR-0039). Вершины приходят в мм DXF вида, Z - от
 * чистого пола этажа (отметка листа; отопление в стяжке имеет отрицательный Z). Перевод в сцену тот
 * же, что у призм: `toScenePoint` (метры, центр модели в нуле, `Z = -y`), по высоте к Z трассы
 * прибавляется чистый пол модели (`routesBaseZMm`; верх плиты, от которого строятся низ стен и плита,
 * ниже на пирог пола).
 *
 * Формат `cad_mep_routes3d.v2`: полилиния с сечением (`shape`) рисуется объёмно - труба цилиндрами
 * по Ø, воздуховод коробами, изоляция полупрозрачной оболочкой; геометрии слоя слиты в один Mesh.
 * Круглая без Ø - труба условного Ø (`DISPLAY_DN_UNKNOWN_MM`). Полилиния без `shape` (файл v1) или
 * короб без размеров - линией, как раньше. Фасонина, арматура, гильзы и приборы - `floor3d-mep-elements.ts`.
 *
 * Выбор кликом (`floor3d-mep-pick.ts`): слитый меш слоя хранит диапазоны треугольников по полилиниям,
 * `InstancedMesh` элементов - соответствие экземпляра элементу; оболочка изоляции и линии v1 в выбор
 * не входят. Выделение - оверлей из тел выбранной трассы или элемента.
 *
 * Полилиния с изделием (`product`, ADR-0080) рисуется лотком, трубой, коробом или кабелем
 * (`floor3d-product-bodies.ts`): меш на пару (слой, вид материала), в каждом - та же карта выбора.
 */

/** Чистый пол модели этажа, мм: отметка листа, а без неё - база модели (`base_z_mm`). */
export const routesBaseZMm = (model: Pick<CadFloor3dRead, 'base_z_mm' | 'heights'>): number =>
  model.heights.floor_elevation_mm ?? model.base_z_mm;

export interface IFloor3dRoutesFrame {
  /** Центр модели этажа: тот же, что у призм плана. */
  readonly center: IFloor3dCenter;
  /** Чистый пол модели (`routesBaseZMm`), мм: от него отсчитан `z_rel` трасс. */
  readonly baseZMm: number;
}

export interface IFloor3dRouteColors {
  /** Цвет слоя трасс по имени (значения токенов темы). */
  readonly layers: Readonly<Record<string, string>>;
  /** Цвет слоя без своего цвета: нейтральный токен темы. */
  readonly fallback: string;
  /** Оболочка изоляции (`--cad-mep-insulation`). */
  readonly insulation: string;
  /** Гильзы (`--cad-mep-sleeve`). */
  readonly sleeve: string;
  /** Выделение выбранной трассы или элемента (`--accent`). */
  readonly accent: string;
  /** Металл лотков, крышек и креплений (`--cad-mep-metal`). */
  readonly metal?: string;
  /** Плита огнезащитного короба (`--cad-mep-firebox`). */
  readonly firebox?: string;
  /** Фон сцены (`--surface`): к нему осветляется цвет трубы. */
  readonly background?: string;
}

export interface IFloor3dRoutePolyline {
  readonly layer: string;
  readonly pts: readonly (readonly number[])[];
  /** С v2: форма и размеры сечения, изоляция; у v1 их нет. */
  readonly shape?: 'round' | 'rect' | null;
  readonly dn_mm?: number | null;
  readonly w_mm?: number | null;
  readonly h_mm?: number | null;
  readonly insulation_mm?: number | null;
  /** С v15: вид полилинии, источник Ø, марка стояка, уклон, квартира; у старых файлов пусто. */
  readonly kind?:
    'route' | 'jumper' | 'riser' | 'leadin' | 'cable' | 'tray' | 'duct' | 'pipe' | 'box' | null;
  readonly dn_source?: 'line' | 'registry' | 'rule' | null;
  readonly mark?: string | null;
  readonly slope?: number | null;
  readonly apt?: string | null;
  /** Изделие линии ЭОМ и СС (`cad_eom`): «Кабель ... в трубе Ø16»; у механики нет. */
  readonly item?: string | null;
  /** Объект расчёта TENDER (ADR-0051): источник и исходная запись для плашки; у трасс движка нет. */
  readonly tender?: ITenderRef | null;
  /** Изделия ADR-0080: ключи справочника вида уже раскрыты. */
  readonly product?: CalcProduct | null;
  readonly cover?: CalcProduct | null;
  readonly clip?: CalcProduct | null;
  readonly contents?: readonly IRouteContent[] | null;
  readonly joints?: readonly IRouteJoint[] | null;
  readonly clip_step_mm?: number | null;
  /** Куда открыт лоток: единичный вектор × 1000, система плана. */
  readonly up?: readonly number[] | null;
}

export interface IFloor3dRoutesOptions {
  /** `ghost` - трубы, крышки и короба полупрозрачны, видно содержимое. По умолчанию `solid`. */
  readonly shells?: ShellMode;
  /** Строить мелкие крепления (`clip` через `clip_step_mm`). */
  readonly clips?: boolean;
  /** Строить содержимое труб и коробов (в режиме `ghost`). По умолчанию да. */
  readonly contents?: boolean;
}

export interface IFloor3dRoutes {
  /** Сменить вид оболочек без перестройки сцены. */
  setShells: (mode: ShellMode) => void;
  /** Крепления не построены: их больше `MAX_CLIPS`. */
  readonly clipsOverflow: boolean;
  readonly group: THREE.Group;
  /** Слои, у которых есть трассы или элементы: по ним применяется видимость. */
  readonly layers: readonly string[];
  /** Меши, по которым работает выбор ВИС: слитые тела трасс и `InstancedMesh` элементов. */
  readonly pickables: readonly THREE.Object3D[];
  /** Выделить трассу или элемент оверлеем; `null` - снять. Переживает смену видимости слоя. */
  setHighlight: (pick: IMepPick | null) => void;
  /** Габарит выделенного в координатах сцены; `null` - ничего не выделено. */
  highlightBox: () => THREE.Box3 | null;
  setLayerVisible: (layer: string, visible: boolean) => void;
  setAllVisible: (visible: boolean) => void;
  dispose: () => void;
}

/** Трассы рисуются после стен: линии под потолком не мерцают вместе с плитой. */
export const ROUTES_RENDER_ORDER = 5;
/** Оболочка изоляции - после самих труб. */
export const INSULATION_RENDER_ORDER = 6;
export const INSULATION_OPACITY = 0.35;
/** Предел скоб на один вызов. */
export const MAX_CLIPS = 40_000;
/** Предел перекладин лестничных лотков на один вызов. */
export const MAX_RUNGS = 200_000;
export const CLIP_MARGIN_MM = 60;

const FALLBACK_COLOR = 'gray';

/**
 * Цвета слоёв трасс из токенов темы (те же `--cad-mep-*`, что у 2D); без цвета - `--text`.
 * `extraTokens` - слои вне списка трасс движка (расчёты TENDER): слой -> имя токена цвета.
 */
export const readFloor3dRouteColors = (
  extraTokens: Readonly<Record<string, string>> = {},
): IFloor3dRouteColors => {
  if (typeof document === 'undefined') {
    return {
      layers: {
        ...readMepColors(() => FALLBACK_COLOR),
        ...Object.fromEntries(Object.keys(extraTokens).map((layer) => [layer, FALLBACK_COLOR])),
      },
      fallback: FALLBACK_COLOR,
      insulation: FALLBACK_COLOR,
      sleeve: FALLBACK_COLOR,
      accent: FALLBACK_COLOR,
      metal: FALLBACK_COLOR,
      firebox: FALLBACK_COLOR,
      background: FALLBACK_COLOR,
    };
  }
  const style = getComputedStyle(document.documentElement);
  const token = (name: string): string => style.getPropertyValue(name).trim() || FALLBACK_COLOR;
  return {
    layers: {
      ...readMepColors(token),
      ...Object.fromEntries(
        Object.entries(extraTokens).map(([layer, name]) => [layer, token(name)]),
      ),
    },
    fallback: token('--text'),
    insulation: token('--cad-mep-insulation'),
    sleeve: token('--cad-mep-sleeve'),
    accent: token('--accent'),
    metal: token('--cad-mep-metal'),
    firebox: token('--cad-mep-firebox'),
    background: token('--surface'),
  };
};

const scenePoints = (
  polyline: IFloor3dRoutePolyline,
  frame: IFloor3dRoutesFrame,
): { readonly points: THREE.Vector3[]; readonly source: (readonly [number, number, number])[] } => {
  const points: THREE.Vector3[] = [];
  const source: (readonly [number, number, number])[] = [];
  for (const point of polyline.pts) {
    const [x, y, zRel] = point;
    if (x === undefined || y === undefined || zRel === undefined) continue;
    if (![x, y, zRel].every(Number.isFinite)) continue;
    const [u, h, v] = toScenePoint(x, y, frame.baseZMm + zRel, frame.center);
    points.push(new THREE.Vector3(u, h, v));
    source.push([x, y, zRel]);
  }
  return { points, source };
};

const push = <T>(map: Map<string, T[]>, key: string, item: T): void => {
  const list = map.get(key);
  if (list === undefined) map.set(key, [item]);
  else list.push(item);
};

/**
 * Трассы этажа: полилиния с сечением - слитые цилиндры или короба (один Mesh на слой) и, при
 * изоляции, отдельная полупрозрачная оболочка; без сечения - `THREE.Line`. Один материал на слой.
 * Вершины с нечисловыми значениями пропускаются. Элементы сети (v2) - в той же группе.
 */
export const buildFloor3dRoutes = (
  polylines: readonly IFloor3dRoutePolyline[],
  colors: IFloor3dRouteColors,
  frame: IFloor3dRoutesFrame,
  elements: readonly IFloor3dMepElement[] = [],
  options: IFloor3dRoutesOptions = {},
): IFloor3dRoutes => {
  const group = new THREE.Group();
  const geometries: THREE.BufferGeometry[] = [];
  const lineMaterials = new Map<string, THREE.LineBasicMaterial>();
  const solidMaterials = new Map<string, THREE.MeshStandardMaterial>();
  const byLayer = new Map<string, THREE.Object3D[]>();
  const pickables: THREE.Object3D[] = [];
  /** Тела трасс слоя по полилиниям: индекс полилинии и её детали (для карты треугольников). */
  const solids = new Map<
    string,
    { readonly index: number; readonly parts: THREE.BufferGeometry[] }[]
  >();
  const shells = new Map<string, THREE.BufferGeometry[]>();
  const hasFittingNear = createFittingLookup(elements);
  const layerColor = (layer: string): THREE.Color =>
    new THREE.Color(colors.layers[layer] ?? colors.fallback);

  const lineMaterialOf = (layer: string): THREE.LineBasicMaterial => {
    const known = lineMaterials.get(layer);
    if (known !== undefined) return known;
    const material = new THREE.LineBasicMaterial({ color: layerColor(layer), depthTest: true });
    lineMaterials.set(layer, material);
    return material;
  };
  const solidMaterialOf = (layer: string): THREE.MeshStandardMaterial => {
    const known = solidMaterials.get(layer);
    if (known !== undefined) return known;
    const material = new THREE.MeshStandardMaterial({ color: layerColor(layer) });
    solidMaterials.set(layer, material);
    return material;
  };
  // Оболочка изоляции: один цвет-токен на все слои, один материал.
  const shellMaterial = new THREE.MeshStandardMaterial({
    color: new THREE.Color(colors.insulation),
    transparent: true,
    opacity: INSULATION_OPACITY,
    depthWrite: false,
  });

  const metal = colors.metal ?? colors.fallback;
  let shellMode: ShellMode = options.shells ?? 'solid';
  const productMaterials = createProductMaterials(
    {
      metal,
      firebox: colors.firebox ?? metal,
      background: colors.background ?? FALLBACK_COLOR,
      layer: layerColor,
    },
    shellMode,
  );
  interface IProductGroup {
    readonly layer: string;
    readonly material: ProductMaterialKind;
    /** Тела по полилиниям: у одного объекта - один диапазон треугольников на меш. */
    readonly items: Map<number, THREE.BufferGeometry[]>;
  }
  const productGroups = new Map<string, IProductGroup>();
  const edgePoints = new Map<string, THREE.Vector3[]>();
  /** Трубы и коробы с кабелями внутри: строятся при первом показе. */
  const filled = new Map<string, number[]>();
  const clips = new Map<string, (IStation & { readonly radius: number })[]>();
  let clipCount = 0;
  const allowRungs = createBudget(MAX_RUNGS);

  const fittingAt =
    (
      polyline: IFloor3dRoutePolyline,
      source: readonly (readonly [number, number, number])[],
      toleranceMm: number,
    ) =>
    (index: number): boolean => {
      const at = source[index];
      return at !== undefined && hasFittingNear(polyline.layer, at[0], at[1], at[2], toleranceMm);
    };

  const addProduct = (
    polyline: IFloor3dRoutePolyline,
    index: number,
    points: readonly THREE.Vector3[],
    source: readonly (readonly [number, number, number])[],
  ): boolean => {
    const shape = productShape(polyline);
    if (shape === null) return false;
    const toleranceMm = ('r' in shape ? shape.r * MM_IN_M : 0) + 10;
    const hasFittingAt = fittingAt(polyline, source, toleranceMm);
    const bodies = productBodies(polyline, points, hasFittingAt, allowRungs);
    if (bodies === null) return false;
    const { layer } = polyline;
    for (const part of bodies.parts) {
      const key = `${layer}|${part.material}`;
      const target = productGroups.get(key) ?? {
        layer,
        material: part.material,
        items: new Map<number, THREE.BufferGeometry[]>(),
      };
      productGroups.set(key, target);
      const list = target.items.get(index);
      if (list === undefined) target.items.set(index, [part.geometry]);
      else list.push(part.geometry);
    }
    for (const point of bodies.edges) push(edgePoints, layer, point);
    if (options.contents !== false && polyline.contents?.length) push(filled, layer, index);
    const step = polyline.clip_step_mm;
    if (options.clips && polyline.clip && typeof step === 'number' && step > 0) {
      const margin = CLIP_MARGIN_MM / MM_IN_M;
      // Счёт до построения: при переборе массив мест не создаётся.
      clipCount += clipCountOf(points, step / MM_IN_M, margin);
      const radius = 'r' in shape ? shape.r : Math.min(shape.w, shape.h) / 2;
      if (clipCount <= MAX_CLIPS) {
        for (const station of clipStations(points, step / MM_IN_M, margin)) {
          push(clips, layer, { ...station, radius });
        }
      }
    }
    return true;
  };

  // Тела полилинии (и её изоляции при `inflateM`): сферы стыка ставятся там, где нет фасонины.
  const bodiesOf = (
    polyline: IFloor3dRoutePolyline,
    points: readonly THREE.Vector3[],
    source: readonly (readonly [number, number, number])[],
    section: RouteSection,
    inflateM = 0,
  ): THREE.BufferGeometry[] => {
    const toleranceMm = (section.shape === 'round' ? section.dnMm / 2 : 0) + 10;
    const hasFittingAt = (index: number): boolean => {
      const at = source[index];
      return at !== undefined && hasFittingNear(polyline.layer, at[0], at[1], at[2], toleranceMm);
    };
    return polylineSolids(points, section, { inflateM, hasFittingAt });
  };

  polylines.forEach((polyline, index) => {
    const { points, source } = scenePoints(polyline, frame);
    if (points.length < 2) return;
    const section = routeSection(polyline);
    const asProduct = addProduct(polyline, index, points, source);
    if (section === null) {
      if (asProduct) return;
      const geometry = new THREE.BufferGeometry().setFromPoints(points);
      geometries.push(geometry);
      const line = new THREE.Line(geometry, lineMaterialOf(polyline.layer));
      line.renderOrder = ROUTES_RENDER_ORDER;
      group.add(line);
      push(byLayer, polyline.layer, line);
      return;
    }
    if (!asProduct) {
      push(solids, polyline.layer, { index, parts: bodiesOf(polyline, points, source, section) });
    }
    const insulation = polyline.insulation_mm;
    if (typeof insulation === 'number' && Number.isFinite(insulation) && insulation > 0) {
      for (const part of bodiesOf(polyline, points, source, section, insulation / MM_IN_M)) {
        push(shells, polyline.layer, part);
      }
    }
  });

  const addMeshes = (
    parts: Map<string, THREE.BufferGeometry[]>,
    materialOf: (layer: string) => THREE.Material,
    renderOrder: number,
  ): void => {
    for (const [layer, list] of parts) {
      const merged = mergeSolids(list);
      if (merged === null) continue;
      geometries.push(merged);
      const mesh = new THREE.Mesh(merged, materialOf(layer));
      mesh.renderOrder = renderOrder;
      group.add(mesh);
      push(byLayer, layer, mesh);
    }
  };
  // Слитое тело с картой «диапазон треугольников -> полилиния» для выбора.
  const addPickMesh = (
    layer: string,
    material: THREE.Material,
    items: Iterable<{ readonly index: number; readonly parts: THREE.BufferGeometry[] }>,
  ): void => {
    const flat: THREE.BufferGeometry[] = [];
    const starts: number[] = [];
    const indices: number[] = [];
    let total = 0;
    for (const item of items) {
      if (item.parts.length === 0) continue;
      starts.push(total);
      indices.push(item.index);
      for (const part of item.parts) {
        total += triangleCount(part);
        flat.push(part);
      }
    }
    const merged = mergeSolids(flat);
    if (merged === null) return;
    geometries.push(merged);
    const mesh = new THREE.Mesh(merged, material);
    mesh.renderOrder = ROUTES_RENDER_ORDER;
    const pickData: IMepRoutePickData = { kind: 'route', starts, indices, total };
    mesh.userData[MEP_PICK_KEY] = pickData;
    group.add(mesh);
    push(byLayer, layer, mesh);
    pickables.push(mesh);
  };
  // Тела трасс: один меш на слой.
  for (const [layer, items] of solids) addPickMesh(layer, solidMaterialOf(layer), items);
  for (const { layer, material, items } of productGroups.values()) {
    addPickMesh(
      layer,
      productMaterials.materialOf(material, layer),
      [...items].map(([index, parts]) => ({ index, parts })),
    );
  }
  for (const [layer, list] of edgePoints) {
    const geometry = new THREE.BufferGeometry().setFromPoints(list);
    geometries.push(geometry);
    const lines = new THREE.LineSegments(geometry, productMaterials.edgeMaterial());
    lines.renderOrder = INSULATION_RENDER_ORDER;
    group.add(lines);
    push(byLayer, layer, lines);
  }
  addMeshes(shells, () => shellMaterial, INSULATION_RENDER_ORDER);

  // Скобы: `InstancedMesh` на слой, в выбор не входят.
  const clipMeshes: THREE.InstancedMesh[] = [];
  const clipsOverflow = clipCount > MAX_CLIPS;
  if (!clipsOverflow && clipCount > 0) {
    const ring = new THREE.TorusGeometry(1.12, 0.18, 4, 10);
    geometries.push(ring);
    for (const [layer, stations] of clips) {
      const mesh = new THREE.InstancedMesh(
        ring,
        productMaterials.materialOf('metal', layer),
        stations.length,
      );
      stations.forEach(({ position, dir, radius }, i) => {
        const size = new THREE.Vector3(radius, radius, radius);
        mesh.setMatrixAt(i, axisBasis(dir).scale(size).setPosition(position));
      });
      mesh.renderOrder = ROUTES_RENDER_ORDER;
      clipMeshes.push(mesh);
      group.add(mesh);
      push(byLayer, layer, mesh);
    }
  }

  // Содержимое труб и коробов: только в режиме `ghost`, строится при первом его включении.
  const hiddenLayers = new Set<string>();
  let contents: THREE.Group | null = null;
  const showContents = (): void => {
    if (contents !== null) {
      contents.visible = shellMode === 'ghost';
      return;
    }
    if (shellMode !== 'ghost' || filled.size === 0) return;
    contents = new THREE.Group();
    group.add(contents);
    for (const [layer, indices] of filled) {
      const bodies = indices.flatMap((index) => {
        const polyline = polylines[index];
        return polyline === undefined
          ? []
          : contentBodies(polyline, scenePoints(polyline, frame).points);
      });
      const merged = mergeSolids(bodies);
      if (merged === null) continue;
      geometries.push(merged);
      const mesh = new THREE.Mesh(merged, productMaterials.materialOf('cable', layer));
      mesh.renderOrder = ROUTES_RENDER_ORDER;
      mesh.visible = !hiddenLayers.has(layer);
      contents.add(mesh);
      push(byLayer, layer, mesh);
    }
  };
  showContents();

  const mepElements: IMepElements = buildMepElements(
    elements,
    { layers: colors.layers, fallback: colors.fallback, sleeve: colors.sleeve, metal },
    frame,
    ROUTES_RENDER_ORDER,
  );
  group.add(mepElements.group);
  pickables.push(...mepElements.pickables);
  const layers = [...new Set([...byLayer.keys(), ...mepElements.layers])];

  // Выделение: оверлей тел выбранной трассы или элемента; скрывается вместе со своим слоем.
  let overlay: {
    readonly highlight: IMepHighlight;
    readonly layer: string;
    readonly disposeInner: () => void;
  } | null = null;
  const clearOverlay = (): void => {
    if (overlay === null) return;
    group.remove(overlay.highlight.group);
    overlay.highlight.dispose();
    overlay.disposeInner();
    overlay = null;
  };
  const highlightBodies = (
    pick: IMepPick,
  ): {
    readonly layer: string;
    readonly bodies: THREE.BufferGeometry[];
    readonly inner: THREE.BufferGeometry[];
  } | null => {
    if (pick.kind === 'element') {
      const element = elements[pick.index];
      const body = element === undefined ? null : mepElementGeometry(element, frame);
      return element === undefined || body === null
        ? null
        : { layer: element.layer, bodies: [body], inner: [] };
    }
    const polyline = polylines[pick.index];
    if (polyline === undefined) return null;
    const section = routeSection(polyline);
    const { points, source } = scenePoints(polyline, frame);
    if (points.length < 2) return null;
    const product = productBodies(polyline, points);
    if (product !== null) {
      return {
        layer: polyline.layer,
        bodies: product.parts.map((part) => part.geometry),
        inner: contentBodies(polyline, points),
      };
    }
    if (section === null) return null;
    return {
      layer: polyline.layer,
      bodies: bodiesOf(polyline, points, source, section),
      inner: [],
    };
  };
  // Содержимое выбранной трубы или короба - поверх оболочки.
  const addInner = (
    parent: THREE.Group,
    layer: string,
    bodies: THREE.BufferGeometry[],
  ): (() => void) => {
    const merged = mergeSolids(bodies);
    if (merged === null) return () => undefined;
    const material = new THREE.MeshBasicMaterial({
      color: layerColor(layer),
      transparent: true,
      depthTest: false,
      depthWrite: false,
    });
    const mesh = new THREE.Mesh(merged, material);
    mesh.renderOrder = 9;
    parent.add(mesh);
    return () => {
      merged.dispose();
      material.dispose();
    };
  };

  return {
    group,
    layers,
    pickables,
    clipsOverflow,
    setShells: (mode) => {
      shellMode = mode;
      productMaterials.setShells(mode);
      showContents();
    },
    setHighlight: (pick) => {
      clearOverlay();
      if (pick === null) return;
      const target = highlightBodies(pick);
      if (target === null) return;
      const highlight = createMepHighlight(target.bodies, colors.accent);
      if (highlight === null) return;
      highlight.group.visible = !hiddenLayers.has(target.layer);
      const disposeInner = addInner(highlight.group, target.layer, target.inner);
      group.add(highlight.group);
      overlay = { highlight, layer: target.layer, disposeInner };
    },
    highlightBox: () => {
      if (overlay === null) return null;
      overlay.highlight.group.updateWorldMatrix(true, true);
      return new THREE.Box3().setFromObject(overlay.highlight.group);
    },
    setLayerVisible: (layer, visible) => {
      if (visible) hiddenLayers.delete(layer);
      else hiddenLayers.add(layer);
      for (const object of byLayer.get(layer) ?? []) object.visible = visible;
      mepElements.setLayerVisible(layer, visible);
      if (overlay !== null && overlay.layer === layer) overlay.highlight.group.visible = visible;
    },
    setAllVisible: (visible) => {
      group.visible = visible;
    },
    dispose: () => {
      clearOverlay();
      for (const geometry of geometries) geometry.dispose();
      for (const material of lineMaterials.values()) material.dispose();
      for (const material of solidMaterials.values()) material.dispose();
      shellMaterial.dispose();
      for (const mesh of clipMeshes) mesh.dispose();
      productMaterials.dispose();
      mepElements.dispose();
      group.clear();
    },
  };
};
