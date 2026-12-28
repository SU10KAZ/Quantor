import * as THREE from 'three';
import { describe, expect, it } from 'vitest';

import {
  boxProfile,
  clipCountOf,
  clipStations,
  packCables,
  rungCount,
  rungStations,
  sweepPath,
  sweepProfile,
  sweepRings,
  sweepRuns,
  trayProfile,
  type ISweepPath,
} from './floor3d-profiles';

const v = (x: number, y: number, z: number): THREE.Vector3 => new THREE.Vector3(x, y, z);

const pathOf = (...points: THREE.Vector3[]): ISweepPath => sweepPath(points) as ISweepPath;

const trianglesOf = (geometry: THREE.BufferGeometry): THREE.Vector3[][] => {
  const position = geometry.getAttribute('position');
  return Array.from({ length: position.count / 3 }, (_, face) =>
    [0, 1, 2].map((k) => new THREE.Vector3().fromBufferAttribute(position, face * 3 + k)),
  );
};

/** Ребра без пары: у замкнутой поверхности без щелей их нет. */
const openEdges = (geometry: THREE.BufferGeometry): number => {
  const key = (p: THREE.Vector3): string =>
    [p.x, p.y, p.z].map((c) => Math.round(c * 1e5) + 0).join(',');
  const balance = new Map<string, number>();
  for (const [a, b, c] of trianglesOf(geometry)) {
    for (const [from, to] of [
      [a!, b!],
      [b!, c!],
      [c!, a!],
    ]) {
      const [p, q] = [key(from!), key(to!)];
      const id = p < q ? `${p}|${q}` : `${q}|${p}`;
      balance.set(id, (balance.get(id) ?? 0) + (p < q ? 1 : -1));
    }
  }
  return [...balance.values()].filter((value) => value !== 0).length;
};

const volume = (geometry: THREE.BufferGeometry): number =>
  trianglesOf(geometry).reduce((sum, [a, b, c]) => sum + a!.dot(b!.clone().cross(c!)) / 6, 0);

const profile = trayProfile(0.3, 0.1, 0.0012, 0.008);

describe('протяжка сечения', () => {
  it.each([
    ['поворот 90° в плане', [v(0, 0, 0), v(2, 0, 0), v(2, 0, -2)]],
    ['опуск', [v(0, 2, 0), v(2, 2, 0), v(2, 0, 0)]],
  ])('%s: замкнутая поверхность без щелей', (_, points) => {
    const geometry = sweepProfile(pathOf(...points), profile);
    expect(openEdges(geometry)).toBe(0);
    expect(volume(geometry)).toBeGreaterThan(0);
  });

  it('сечение в вершине лежит в плоскости биссектрисы', () => {
    const path = pathOf(v(0, 0, 0), v(2, 0, 0), v(2, 0, -2));
    const normal = v(1, 0, -1).normalize();
    for (const point of sweepRings(path, profile.outer)[1]!) {
      expect(
        point
          .clone()
          .sub(v(2, 0, 0))
          .dot(normal),
      ).toBeCloseTo(0, 9);
    }
  });

  it('up: в плане остаётся вертикальной, на опуске поворачивается вместе с трассой', () => {
    const plan = pathOf(v(0, 0, 0), v(2, 0, 0), v(2, 0, -2));
    expect(plan.ups[1]!.y).toBeCloseTo(1);
    const drop = pathOf(v(0, 2, 0), v(2, 2, 0), v(2, 0, 0));
    expect(drop.ups[1]!.x).toBeCloseTo(1);
    expect(drop.ups[1]!.y).toBeCloseTo(0);
  });

  it('up вертикального начала без заданной: ось Y плана у широкого, X - у высокого', () => {
    const points = [v(0, 0, 0), v(0, 2, 0)];
    expect(sweepPath(points, { wide: true })!.ups[0]!.z).toBeCloseTo(-1);
    expect(sweepPath(points, { wide: false })!.ups[0]!.x).toBeCloseTo(1);
  });

  it('острый угол и разворот не уносят вершины', () => {
    for (const end of [v(0, 0, -0.02), v(0, 0, 0)]) {
      const path = pathOf(v(0, 0, 0), v(2, 0, 0), end);
      for (const point of sweepRings(path, profile.outer)[1]!) {
        expect(point.distanceTo(v(2, 0, 0))).toBeLessThan(1);
      }
    }
  });

  it('полый короб замкнут, объём - только стенки', () => {
    const geometry = sweepProfile(pathOf(v(0, 0, 0), v(1, 0, 0)), boxProfile(0.4, 0.2, 0.02));
    expect(openEdges(geometry)).toBe(0);
    expect(volume(geometry)).toBeCloseTo(0.4 * 0.2 - 0.36 * 0.16, 6);
  });
});

describe('рамка сечения, как у генератора', () => {
  const UP = v(0, 1, 0);
  // Метры сцены: X и Z - план, Y - высота.
  it.each([
    ['X, вниз, Y плана', [v(0, 2, 0), v(2, 2, 0), v(2, 0, 0), v(2, 0, -2)], 1],
    ['X, вниз, -X', [v(0, 2, 0), v(2, 2, 0), v(2, 0, 0), v(0, 0, 0)], 1],
    ['вверх, +Y плана', [v(0, 0, 0), v(0, 2, 0), v(0, 2, -2)], 1],
    ['вверх, -Y плана', [v(0, 0, 0), v(0, 2, 0), v(0, 2, 2)], 0],
    ['вверх, X', [v(0, 0, 0), v(0, 2, 0), v(2, 2, 0)], 1],
    ['поворот в плане', [v(0, 0, 0), v(2, 0, 0), v(2, 0, -2)], 0],
    ['опуск под 45°', [v(0, 2, 0), v(2, 2, 0), v(3, 1, 0), v(5, 1, 0)], 0],
    ['подъём под 45°', [v(0, 0, 0), v(2, 0, 0), v(3, 1, 0), v(5, 1, 0)], 0],
  ] as const)('%s', (_, points, broken) => {
    const path = pathOf(...points);
    path.dirs.forEach((dir, i) => {
      if (Math.abs(dir.y) < 1e-3) expect(path.ups[i]!.distanceTo(UP)).toBeLessThan(1e-9);
      expect(path.ups[i]!.dot(dir)).toBeCloseTo(0);
    });
    const runs = sweepRuns(path);
    // `broken` - число стыков без усовки.
    expect(runs).toHaveLength(broken + 1);
    const geometry = sweepProfile(path, profile);
    expect(openEdges(geometry)).toBe(0);
    for (const run of runs) expect(volume(sweepProfile(run, profile))).toBeGreaterThan(0);
  });

  it('опуск и подъём под 45°: up наклонного участка - перенос с соседнего', () => {
    const drop = pathOf(v(0, 2, 0), v(2, 2, 0), v(3, 1, 0));
    expect(drop.ups[1]!.x).toBeCloseTo(Math.SQRT1_2);
    expect(drop.ups[1]!.y).toBeCloseTo(Math.SQRT1_2);
    const rise = pathOf(v(0, 0, 0), v(2, 0, 0), v(3, 1, 0));
    expect(rise.ups[1]!.x).toBeCloseTo(-Math.SQRT1_2);
    expect(rise.ups[1]!.y).toBeCloseTo(Math.SQRT1_2);
  });

  it('после опуска лоток не на боку: ширина - по горизонтали', () => {
    const path = pathOf(v(0, 2, 0), v(2, 2, 0), v(2, 0, 0), v(2, 0, -2));
    const geometry = sweepProfile(sweepRuns(path)[1]!, profile);
    geometry.computeBoundingBox();
    const size = geometry.boundingBox!.getSize(new THREE.Vector3());
    expect(size.x).toBeCloseTo(0.3);
    expect(size.y).toBeCloseTo(0.1);
  });

  it('up из поля берёт только негоризонтальный первый участок', () => {
    const up = v(0, 0, -1);
    expect(sweepPath([v(0, 0, 0), v(2, 0, 0)], { up })!.ups[0]!.y).toBeCloseTo(1);
    expect(sweepPath([v(0, 0, 0), v(0, 2, 0)], { up })!.ups[0]!.z).toBeCloseTo(-1);
  });
});

describe('расстановка и укладка', () => {
  it('число перекладин и скоб совпадает с расстановкой', () => {
    for (const length of [0.02, 0.17, 1, 3, 7.35]) {
      for (const pitch of [0.02, 0.3, 0.5]) {
        expect(rungCount(length, pitch, 0.03)).toBe(rungStations(length, pitch, 0.03).length);
        const points = [v(0, 0, 0), v(length, 0, 0)];
        expect(clipCountOf(points, pitch, 0.06)).toBe(clipStations(points, pitch, 0.06).length);
      }
    }
  });

  it('одна и та же укладка берётся из кеша', () => {
    const space = { shape: 'circle', r: 0.02 } as const;
    expect(packCables(space, [0.005, 0.004], false)).toBe(
      packCables({ ...space }, [0.005, 0.004], false),
    );
  });

  it('перекладины по шагу, не ближе 30 мм к вершине', () => {
    expect(rungStations(3, 0.3, 0.03)).toHaveLength(10);
    expect(rungStations(3, 0.3, 0.03)[0]).toBeCloseTo(0.15);
    expect(rungStations(0.17, 0.3, 0.03)).toHaveLength(0);
  });

  it('скобы отступают от вершин', () => {
    const stations = clipStations([v(0, 0, 0), v(1, 0, 0)], 0.3, 0.06);
    expect(stations.map((item) => item.position.x)).toEqual(
      [0.06, 0.36, 0.66].map((x) => expect.closeTo(x, 9)),
    );
  });

  it('кабели в трубе - на нижней стенке и внутри диаметра, без нахлёста', () => {
    const places = packCables({ shape: 'circle', r: 0.02 }, [0.006, 0.006, 0.006, 0.006], false);
    expect(places).toHaveLength(4);
    expect(places[0]!.u).toBeCloseTo(-0.014);
    expect(places[1]!.u).toBeLessThan(0);
    places.forEach((a, i) => {
      expect(Math.hypot(a.s, a.u) + a.r).toBeLessThanOrEqual(0.02 + 1e-9);
      places.slice(i + 1).forEach((b) => {
        expect(Math.hypot(a.s - b.s, a.u - b.u)).toBeGreaterThanOrEqual(a.r + b.r - 1e-9);
      });
    });
  });

  it('пучок по центру; не помещаются - тоньше, но внутри', () => {
    expect(packCables({ shape: 'circle', r: 0.02 }, [0.005], true)[0]).toMatchObject({
      s: 0,
      u: 0,
    });
    const crowded = packCables({ shape: 'circle', r: 0.01 }, Array(9).fill(0.005), false);
    expect(crowded).toHaveLength(9);
    for (const place of crowded) {
      expect(Math.hypot(place.s, place.u) + place.r).toBeLessThanOrEqual(0.01 + 1e-9);
    }
  });
});
