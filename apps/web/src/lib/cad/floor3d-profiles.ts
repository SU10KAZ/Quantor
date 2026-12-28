import * as THREE from 'three';

/**
 * Чистые функции геометрии изделий трасс (ADR-0072): протяжка сечения вдоль ломаной с усовкой,
 * сечения лотков, крышки и короба, укладка кабелей, расстановка перекладин и скоб. Метры сцены
 * (`Y` - высота, `Z = -y` плана). Точка сечения - `[s, u]`: `s` вправо по ходу (`d × up`), `u` по `up`.
 */

export type ProfilePoint = readonly [number, number];

export interface IProfile {
  readonly outer: readonly ProfilePoint[];
  readonly holes?: readonly (readonly ProfilePoint[])[];
}

/** Ломаная с рамкой сечения: `dirs` и `ups` - по участкам. */
export interface ISweepPath {
  readonly points: readonly THREE.Vector3[];
  readonly dirs: readonly THREE.Vector3[];
  readonly ups: readonly THREE.Vector3[];
}

/** Предел выноса вершины усовки вдоль участка: во столько раз от её отступа от оси. */
export const MITRE_LIMIT = 4;

const MIN_LENGTH_M = 1e-6;
/** Пороги по вертикальной составляющей хода - как в `frames()` генератора `cad_eom`. */
const HORIZONTAL_Y = 1e-3;
const VERTICAL_Y = 0.999;
/** Рамки соседних участков расходятся сильнее, чем на 10°, - скрутка, усовки нет. */
const TWIST_COS = Math.cos(Math.PI / 18);
const WORLD_UP = new THREE.Vector3(0, 1, 0);

const at = <T>(list: readonly T[], index: number): T => {
  const item = list[index];
  if (item === undefined) throw new RangeError(`нет элемента ${index}`);
  return item;
};

/** Составляющая `vector`, поперечная `dir`, единичной длины; `null` - векторы параллельны. */
const across = (vector: THREE.Vector3, dir: THREE.Vector3): THREE.Vector3 | null => {
  const result = vector.clone().addScaledVector(dir, -vector.dot(dir));
  return result.lengthSq() < 1e-6 ? null : result.normalize();
};

/**
 * `up` участка без заданного: у горизонтального и наклонного - вверх; у вертикального - ось Y плана
 * (`-Z` сцены), если сечение не уже своей высоты, иначе ось X плана.
 */
export const defaultUp = (dir: THREE.Vector3, wide: boolean): THREE.Vector3 => {
  const hint =
    Math.abs(dir.y) <= VERTICAL_Y
      ? WORLD_UP
      : wide
        ? new THREE.Vector3(0, 0, -1)
        : new THREE.Vector3(1, 0, 0);
  return across(hint, dir) ?? across(new THREE.Vector3(1, 0, 0), dir) ?? WORLD_UP.clone();
};

/** Перенос `up` на следующий участок вращением на угол излома; у разворота оси нет - без вращения. */
const transport = (
  up: THREE.Vector3,
  from: THREE.Vector3,
  to: THREE.Vector3,
): THREE.Vector3 | null => {
  const next = up.clone();
  if (new THREE.Vector3().crossVectors(from, to).lengthSq() > 1e-12) {
    next.applyQuaternion(new THREE.Quaternion().setFromUnitVectors(from, to));
  }
  return across(next, to);
};

export interface ISweepPathOptions {
  /** `up` из поля: берёт только негоризонтальный первый участок; нет - `defaultUp`. */
  readonly up?: THREE.Vector3 | null;
  /** Сечение не уже своей высоты (для вертикального начала). */
  readonly wide?: boolean;
}

/**
 * Рамка участков, тот же алгоритм, что у `frames()` генератора `cad_eom`: на горизонтальном `up`
 * строго вверх, иначе переносится с предыдущего участка. `null` - ломаная без длины.
 */
export const sweepPath = (
  source: readonly THREE.Vector3[],
  { up = null, wide = true }: ISweepPathOptions = {},
): ISweepPath | null => {
  const points: THREE.Vector3[] = [];
  for (const point of source) {
    const last = points[points.length - 1];
    if (last === undefined || last.distanceTo(point) > MIN_LENGTH_M) points.push(point);
  }
  if (points.length < 2) return null;
  const dirs = points.slice(1).map((point, i) => point.clone().sub(at(points, i)).normalize());
  const ups: THREE.Vector3[] = [];
  dirs.forEach((dir, i) => {
    const carried =
      Math.abs(dir.y) < HORIZONTAL_Y
        ? across(WORLD_UP, dir)
        : i > 0
          ? transport(at(ups, i - 1), at(dirs, i - 1), dir)
          : up === null
            ? null
            : across(up, dir);
    ups.push(carried ?? defaultUp(dir, wide));
  });
  return { points, dirs, ups };
};

/** Куски без скрутки: на стыке кусков участки заканчиваются своими сечениями, без усовки. */
export const sweepRuns = (path: ISweepPath): ISweepPath[] => {
  const runs: ISweepPath[] = [];
  let start = 0;
  for (let i = 1; i <= path.dirs.length; i += 1) {
    if (i < path.dirs.length) {
      const carried = transport(at(path.ups, i - 1), at(path.dirs, i - 1), at(path.dirs, i));
      if (carried !== null && carried.dot(at(path.ups, i)) >= TWIST_COS) continue;
    }
    runs.push({
      points: path.points.slice(start, i + 1),
      dirs: path.dirs.slice(start, i),
      ups: path.ups.slice(start, i),
    });
    start = i;
  }
  return runs;
};

export const sideOf = (path: ISweepPath, segment: number): THREE.Vector3 =>
  new THREE.Vector3().crossVectors(at(path.dirs, segment), at(path.ups, segment));

/**
 * Сечения контура в вершинах ломаной: `rings[вершина][точка]`. Во внутренней вершине сечение лежит
 * в плоскости биссектрисы и общее для обоих участков - щелей и нахлёстов нет.
 */
export const sweepRings = (path: ISweepPath, contour: readonly ProfilePoint[]): THREE.Vector3[][] =>
  path.points.map((point, i) => {
    const segment = Math.max(0, i - 1);
    const dir = at(path.dirs, segment);
    const up = at(path.ups, segment);
    const side = sideOf(path, segment);
    const next = i > 0 && i < path.points.length - 1 ? at(path.dirs, i) : null;
    const normal = next === null ? null : dir.clone().add(next);
    if (normal !== null && normal.lengthSq() > 1e-8) normal.normalize();
    return contour.map(([s, u]) => {
      const offset = side.clone().multiplyScalar(s).addScaledVector(up, u);
      const result = point.clone().add(offset);
      if (normal === null) return result;
      const cos = dir.dot(normal);
      if (cos < 1e-6) return result;
      const reach = MITRE_LIMIT * offset.length();
      const shift = THREE.MathUtils.clamp(-offset.dot(normal) / cos, -reach, reach);
      return result.addScaledVector(dir, shift);
    });
  });

const oriented = (contour: readonly ProfilePoint[], ccw: boolean): ProfilePoint[] => {
  const area = THREE.ShapeUtils.area(contour.map(([s, u]) => new THREE.Vector2(s, u)));
  return area > 0 === ccw ? [...contour] : [...contour].reverse();
};

/**
 * Тело протяжки сечения (неиндексированное, с торцами). UV в метрах: `u` - вдоль оси, `v` - поперёк
 * по координате сечения (обе стороны листа дают один и тот же рисунок прорезей).
 */
export const sweepProfile = (path: ISweepPath, profile: IProfile): THREE.BufferGeometry => {
  const contours = [
    oriented(profile.outer, true),
    ...(profile.holes ?? []).map((hole) => oriented(hole, false)),
  ];
  const flat = contours.flat();
  const minS = Math.min(...flat.map(([s]) => s));
  const minU = Math.min(...flat.map(([, u]) => u));
  const positions: number[] = [];
  const uvs: number[] = [];
  const put = (point: THREE.Vector3, u: number, v: number): void => {
    positions.push(point.x, point.y, point.z);
    uvs.push(u, v);
  };
  const [outer, ...holes] = contours.map((contour) =>
    contour.map(([s, u]) => new THREE.Vector2(s, u)),
  );
  const faces = THREE.ShapeUtils.triangulateShape([...(outer ?? [])], holes);
  /** Длина трассы до начала куска. */
  let passed = 0;
  for (const run of sweepRuns(path)) {
    const lengths: number[] = [passed];
    for (let i = 1; i < run.points.length; i += 1) {
      lengths.push(at(lengths, i - 1) + at(run.points, i).distanceTo(at(run.points, i - 1)));
    }
    passed = at(lengths, lengths.length - 1);
    for (const contour of contours) {
      const rings = sweepRings(run, contour);
      for (let segment = 0; segment < run.dirs.length; segment += 1) {
        const origin = at(run.points, segment);
        const dir = at(run.dirs, segment);
        const along = (point: THREE.Vector3): number =>
          at(lengths, segment) + point.clone().sub(origin).dot(dir);
        const start = at(rings, segment);
        const end = at(rings, segment + 1);
        for (let a = 0; a < contour.length; a += 1) {
          const b = (a + 1) % contour.length;
          const [as, au] = at(contour, a);
          const [bs, bu] = at(contour, b);
          const flatEdge = Math.abs(bs - as) >= Math.abs(bu - au);
          const va = flatEdge ? as - minS : au - minU;
          const vb = flatEdge ? bs - minS : bu - minU;
          const [a0, b0, a1, b1] = [at(start, a), at(start, b), at(end, a), at(end, b)];
          put(a0, along(a0), va);
          put(b1, along(b1), vb);
          put(b0, along(b0), vb);
          put(a0, along(a0), va);
          put(a1, along(a1), va);
          put(b1, along(b1), vb);
        }
      }
    }
    const startCap = contours.flatMap((contour) => at(sweepRings(run, contour), 0));
    const endCap = contours.flatMap((contour) =>
      at(sweepRings(run, contour), run.points.length - 1),
    );
    for (const face of faces) {
      const [a, b, c] = face as [number, number, number];
      for (const i of [a, b, c]) put(at(startCap, i), 0, 0);
      for (const i of [a, c, b]) put(at(endCap, i), 0, 0);
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2));
  geometry.computeVertexNormals();
  return geometry;
};

/** Рёбра протяжки парами точек: продольные и контуры сечений во всех вершинах. */
export const sweepEdges = (path: ISweepPath, profile: IProfile): THREE.Vector3[] => {
  const result: THREE.Vector3[] = [];
  for (const run of sweepRuns(path)) {
    for (const contour of [profile.outer, ...(profile.holes ?? [])]) {
      const rings = sweepRings(run, contour);
      rings.forEach((ring, i) => {
        ring.forEach((point, k) => {
          result.push(point, at(ring, (k + 1) % ring.length));
          const next = rings[i + 1];
          if (next !== undefined) result.push(point, at(next, k));
        });
      });
    }
  }
  return result;
};

export const rectProfile = (w: number, h: number, s = 0, u = 0): IProfile => ({
  outer: [
    [s - w / 2, u - h / 2],
    [s + w / 2, u - h / 2],
    [s + w / 2, u + h / 2],
    [s - w / 2, u + h / 2],
  ],
});

export const circleProfile = (radius: number, s = 0, u = 0, segments = 8): IProfile => ({
  outer: Array.from({ length: segments }, (_, i) => {
    const angle = (i / segments) * Math.PI * 2;
    return [s + radius * Math.cos(angle), u + radius * Math.sin(angle)] as const;
  }),
});

/** Лоток из листа: дно и два борта, борт с отбортовкой внутрь `lip` (0 - без неё). Открыт по `up`. */
export const trayProfile = (w: number, h: number, t: number, lip: number): IProfile => {
  const x = w / 2;
  const y = h / 2;
  const bend = Math.max(t, Math.min(lip, x - t));
  const right: ProfilePoint[] = [
    [x, -y],
    [x, y],
    [x - bend, y],
    [x - bend, y - t],
    [x - t, y - t],
    [x - t, -y + t],
  ];
  const left = right.map(([s, u]) => [-s, u] as const).reverse();
  return { outer: [...right, ...left] };
};

/** Лонжерон лестничного лотка: стенка и полки внутрь. `side`: -1 - левый, 1 - правый. */
export const railProfile = (
  w: number,
  h: number,
  t: number,
  flange: number,
  side: -1 | 1,
): IProfile => {
  const x = w / 2;
  const y = h / 2;
  const points: ProfilePoint[] = [
    [x, -y],
    [x, y],
    [x - flange, y],
    [x - flange, y - t],
    [x - t, y - t],
    [x - t, -y + t],
    [x - flange, -y + t],
    [x - flange, -y],
  ];
  return { outer: points.map(([s, u]) => [side * s, u] as const) };
};

/** Крышка лотка `w × h`: лист по верху бортов с загибом вниз `drop` снаружи бортов. */
export const coverProfile = (w: number, h: number, t: number, drop: number): IProfile => {
  const x = w / 2;
  const top = h / 2;
  return {
    outer: [
      [-x - t, top - drop],
      [-x - t, top + t],
      [x + t, top + t],
      [x + t, top - drop],
      [x, top - drop],
      [x, top],
      [-x, top],
      [-x, top - drop],
    ],
  };
};

/** Полый прямоугольный короб: `w × h` - наружный габарит. */
export const boxProfile = (w: number, h: number, t: number): IProfile => {
  const wall = Math.min(t, Math.min(w, h) * 0.45);
  return {
    outer: rectProfile(w, h).outer,
    holes: [rectProfile(w - 2 * wall, h - 2 * wall).outer],
  };
};

/** Число перекладин участка - без построения массива. */
export const rungCount = (length: number, pitch: number, clearance: number): number => {
  if (!(pitch > 0)) return 0;
  const first = Math.max(0, Math.ceil((clearance - 1e-9 - pitch / 2) / pitch));
  const last = Math.floor((length - clearance + 1e-9 - pitch / 2) / pitch);
  return Math.max(0, last - first + 1);
};

/** Перекладины участка: от начала, через `pitch`, не ближе `clearance` к вершинам. */
export const rungStations = (length: number, pitch: number, clearance: number): number[] => {
  const result: number[] = [];
  if (!(pitch > 0)) return result;
  for (let d = pitch / 2; d <= length - clearance + 1e-9; d += pitch) {
    if (d >= clearance - 1e-9) result.push(d);
  }
  return result;
};

export interface IStation {
  readonly position: THREE.Vector3;
  readonly dir: THREE.Vector3;
}

const stationsOn = (length: number, step: number, margin: number): number =>
  length < MIN_LENGTH_M ? 0 : Math.max(0, Math.floor((length - 2 * margin + 1e-9) / step) + 1);

/** Число мест крепления - без построения массива. */
export const clipCountOf = (
  points: readonly THREE.Vector3[],
  step: number,
  margin: number,
): number => {
  let total = 0;
  if (!(step > 0)) return total;
  for (let i = 1; i < points.length; i += 1) {
    total += stationsOn(at(points, i - 1).distanceTo(at(points, i)), step, margin);
  }
  return total;
};

/** Места крепления по участкам: от `margin` через `step`, не ближе `margin` к вершинам. */
export const clipStations = (
  points: readonly THREE.Vector3[],
  step: number,
  margin: number,
): IStation[] => {
  const result: IStation[] = [];
  if (!(step > 0)) return result;
  for (let i = 1; i < points.length; i += 1) {
    const a = at(points, i - 1);
    const count = stationsOn(a.distanceTo(at(points, i)), step, margin);
    if (count < 1) continue;
    const dir = at(points, i).clone().sub(a).normalize();
    for (let k = 0; k < count; k += 1) {
      result.push({ position: a.clone().addScaledVector(dir, margin + k * step), dir });
    }
  }
  return result;
};

export type CableSpace =
  | { readonly shape: 'circle'; readonly r: number }
  | { readonly shape: 'rect'; readonly w: number; readonly h: number };

export interface ICablePlace {
  readonly s: number;
  readonly u: number;
  /** Радиус для отрисовки: меньше паспортного, только если кабели не помещаются. */
  readonly r: number;
}

const GRID_STEPS = 24;
const SHRINK = 0.85;

const tryPack = (
  space: CableSpace,
  radii: readonly number[],
  bundle: boolean,
): ICablePlace[] | null => {
  const order = radii.map((_, i) => i).sort((a, b) => at(radii, b) - at(radii, a));
  const placed: ICablePlace[] = [];
  const result = new Array<ICablePlace>(radii.length);
  for (const index of order) {
    const r = at(radii, index);
    const halfS = space.shape === 'circle' ? space.r - r : space.w / 2 - r;
    const halfU = space.shape === 'circle' ? space.r - r : space.h / 2 - r;
    if (halfS < -1e-9 || halfU < -1e-9) return null;
    let best: ICablePlace | null = null;
    let bestScore: readonly [number, number] = [Infinity, Infinity];
    for (let j = -GRID_STEPS; j <= GRID_STEPS; j += 1) {
      const u = (j / GRID_STEPS) * Math.max(0, halfU);
      for (let i = -GRID_STEPS; i <= GRID_STEPS; i += 1) {
        const s = (i / GRID_STEPS) * Math.max(0, halfS);
        if (space.shape === 'circle' && Math.hypot(s, u) > halfS + 1e-9) continue;
        // Пучок - ближе к центру; иначе ниже, при равенстве - ближе к середине.
        const score: readonly [number, number] = bundle ? [s * s + u * u, u] : [u, Math.abs(s)];
        if (score[0] > bestScore[0] || (score[0] === bestScore[0] && score[1] >= bestScore[1]))
          continue;
        if (placed.some((other) => Math.hypot(other.s - s, other.u - u) < other.r + r - 1e-9))
          continue;
        best = { s, u, r };
        bestScore = score;
      }
    }
    if (best === null) return null;
    placed.push(best);
    result[index] = best;
  }
  return result;
};

/** Укладки по пространству и диаметрам: одна труба повторяется на этажах тысячи раз. */
const packed = new Map<string, readonly ICablePlace[]>();
const PACKED_LIMIT = 500;

const pack = (
  space: CableSpace,
  radii: readonly number[],
  bundle: boolean,
): readonly ICablePlace[] => {
  let scale = 1;
  for (let attempt = 0; attempt < 30; attempt += 1) {
    const result = tryPack(
      space,
      radii.map((r) => r * scale),
      bundle,
    );
    if (result !== null) return result;
    scale *= SHRINK;
  }
  return [];
};

/**
 * Укладка кабелей в трубе или коробе: на нижней стенке рядом, не помещаются - вторым рядом;
 * `bundle` (вертикальный участок) - пучком по центру. Переполненное сечение - кабели тоньше.
 */
export const packCables = (
  space: CableSpace,
  radii: readonly number[],
  bundle: boolean,
): readonly ICablePlace[] => {
  const key = JSON.stringify([space, bundle, radii]);
  const known = packed.get(key);
  if (known !== undefined) return known;
  const result = pack(space, radii, bundle);
  if (packed.size >= PACKED_LIMIT) packed.clear();
  packed.set(key, result);
  return result;
};
