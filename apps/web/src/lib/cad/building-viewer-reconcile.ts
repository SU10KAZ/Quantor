import * as THREE from 'three';

import { buildFloor, type IFloorEntry } from './building-viewer-floor';
import {
  explodeOffsets,
  type IViewerLevel,
  type SceneFloor,
  type ScenePlan,
} from './building-viewer-geometry';

// Только входы buildFloor. У копий разные ключи, ID конструкций и абсолютные отметки.
// Убираем шум вычитания отметок в метрах до нанометра, контуры не округляем.
const localShape = (spec: SceneFloor) => {
  const y = (value: number): number => Math.round((value - spec.slabTop) * 1e9) / 1e9;
  const level = ({ id, shell, holes, top, depth, probe, tone }: IViewerLevel): IViewerLevel => ({
    id,
    shell,
    holes,
    top: y(top),
    depth,
    probe,
    tone,
  });
  return {
    shell: spec.shell,
    extraShells: spec.extraShells,
    slabBottom: y(spec.slabBottom),
    slabTop: 0,
    volumeTop: y(spec.volumeTop),
    wallTop: y(spec.wallTop),
    intervalTop: spec.intervalTop === undefined ? undefined : y(spec.intervalTop),
    hideSlab: spec.hideSlab,
    tone: spec.tone,
    surfaceOnly: spec.surfaceOnly,
    levels: spec.levels.map(level),
    maskVerticals: spec.maskVerticals?.map(level),
    maskBeams: spec.maskBeams?.map((beam) => ({ ...beam, top: y(beam.top) })),
    stairs: spec.stairs?.map((s) => ({
      ...level(s),
      inferred: s.inferred,
      riserBottom: s.riserBottom === undefined ? undefined : y(s.riserBottom),
    })),
    walls: spec.walls.map(({ shell, material, top }) => ({
      id: '',
      shell,
      material,
      top: top === undefined ? undefined : y(top),
    })),
    windows: spec.windows.map((w) => ({
      id: '',
      shell: w.shell,
      accepted: w.accepted,
      sillBottom: y(w.sillBottom),
      glassBottom: y(w.glassBottom),
      glassTop: y(w.glassTop),
      lintelTop: y(w.lintelTop),
    })),
  };
};

interface IShape {
  readonly shape: ReturnType<typeof localShape>;
  readonly signature: string;
}

// Тот же объект этажа в следующем плане (срез, выключенный том) заново не сериализуется.
const shapes = new WeakMap<SceneFloor, IShape>();
const shapeOf = (spec: SceneFloor): IShape => {
  const known = shapes.get(spec);
  if (known) return known;
  const shape = localShape(spec);
  const made = { shape, signature: JSON.stringify(shape) };
  shapes.set(spec, made);
  return made;
};

const instance = (source: IFloorEntry, key: string): IFloorEntry => {
  const group = new THREE.Group();
  group.userData.floorKey = key;
  const meshes = new Map(
    [...source.meshes].map(([part, original]) => {
      const mesh = new THREE.Mesh(original.geometry, original.material.clone());
      mesh.userData.floorKey = key;
      group.add(mesh);
      return [part, mesh] as const;
    }),
  );
  return { ...source, key, group, meshes };
};

interface IFloorBatch {
  readonly source: IFloorEntry;
  readonly entries: Map<string, IFloorEntry>;
}

// Полный ключ вместо короткого хеша с риском коллизии. Одна строка и один комплект
// буферов на уникальную форму текущей сцены; ни истории, ни глобального кеша.
export const createFloorReconciler = (root: THREE.Group) => {
  let live = new Map<string, IFloorBatch>();
  return (plan: ScenePlan | null): IFloorEntry[] => {
    const next = new Map<string, IFloorBatch>();
    const entries: IFloorEntry[] = [];
    const offsets = plan && explodeOffsets(plan);
    for (const spec of plan?.floors ?? []) {
      const { shape, signature } = shapeOf(spec);
      if (next.get(signature)?.entries.has(spec.key)) continue;
      const previous = live.get(signature);
      const source = next.get(signature)?.source ?? previous?.source;
      const existing = previous?.entries.get(spec.key);
      const base =
        existing ?? (source ? instance(source, spec.key) : buildFloor({ ...spec, ...shape }, 0));
      if (!base) continue;
      // Группа с внешним слоем TENDER смещается только при разнесении.
      for (const mesh of base.meshes.values()) mesh.position.y = spec.slabTop;
      const entry = { ...base, ghost: spec.ghost === true, offset: offsets?.get(spec.key) ?? 0 };
      if (!existing) root.add(entry.group);
      const batch = next.get(signature) ?? {
        source: entry,
        entries: new Map<string, IFloorEntry>(),
      };
      batch.entries.set(entry.key, entry);
      next.set(signature, batch);
      entries.push(entry);
    }

    for (const [signature, batch] of live) {
      const retained = next.get(signature);
      for (const entry of batch.entries.values()) {
        if (retained?.entries.has(entry.key)) continue;
        root.remove(entry.group);
        entry.group.clear();
        for (const mesh of entry.meshes.values()) mesh.material.dispose();
      }
      if (!retained) {
        for (const mesh of batch.source.meshes.values()) mesh.geometry.dispose();
      }
    }
    live = next;
    return entries;
  };
};
