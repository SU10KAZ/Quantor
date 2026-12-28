import * as THREE from 'three';

import { SHELL_KINDS, type ProductMaterialKind } from './floor3d-product-bodies';

/**
 * Материалы изделий трасс и рисунки прорезей, ячейки и гофры (`DataTexture`, генерируются кодом).
 * Один материал на вид (у трубы и кабеля - на вид и слой).
 */

export type ShellMode = 'solid' | 'ghost';

export const GHOST_OPACITY = 0.4;
/** Прорезь 25×7 мм, ячейка 50×50 мм. */
export const SLOT_CELL_MM = 50;
/** Ячейка проволочного лотка: 100 вдоль, 50 поперёк. */
export const WIRE_CELL_MM = { along: 100, across: 50 } as const;
export const CORRUGATION_PITCH_MM = 6;

export interface IProductColors {
  readonly metal: string;
  readonly firebox: string;
  readonly background: string;
  readonly layer: (layer: string) => THREE.Color;
}

export interface IProductMaterials {
  readonly materialOf: (kind: ProductMaterialKind, layer: string) => THREE.MeshStandardMaterial;
  readonly edgeMaterial: () => THREE.LineBasicMaterial;
  readonly setShells: (mode: ShellMode) => void;
  readonly dispose: () => void;
}

/** Рисунок по ячейке в метрах: `value(x, y)` - яркость 0..255 в долях ячейки. */
const pattern = (
  width: number,
  height: number,
  cellU: number,
  cellV: number,
  value: (x: number, y: number) => number,
): THREE.DataTexture => {
  const data = new Uint8Array(width * height * 4);
  for (let j = 0; j < height; j += 1) {
    for (let i = 0; i < width; i += 1) {
      const level = value((i + 0.5) / width, (j + 0.5) / height);
      data.set([level, level, level, 255], (j * width + i) * 4);
    }
  }
  const texture = new THREE.DataTexture(data, width, height);
  texture.wrapS = THREE.RepeatWrapping;
  texture.wrapT = THREE.RepeatWrapping;
  texture.magFilter = THREE.LinearFilter;
  texture.minFilter = THREE.LinearMipmapLinearFilter;
  texture.generateMipmaps = true;
  texture.anisotropy = 4;
  texture.repeat.set(1000 / cellU, 1000 / cellV);
  texture.needsUpdate = true;
  return texture;
};

const slots = (): THREE.DataTexture =>
  pattern(64, 64, SLOT_CELL_MM, SLOT_CELL_MM, (x, y) =>
    Math.abs(x - 0.5) * SLOT_CELL_MM < 12.5 && Math.abs(y - 0.5) * SLOT_CELL_MM < 3.5 ? 0 : 255,
  );

const mesh = (): THREE.DataTexture =>
  pattern(64, 32, WIRE_CELL_MM.along, WIRE_CELL_MM.across, (x, y) =>
    Math.min(x, 1 - x) * WIRE_CELL_MM.along < 2.5 || Math.min(y, 1 - y) * WIRE_CELL_MM.across < 2.5
      ? 255
      : 0,
  );

const rings = (): THREE.DataTexture =>
  pattern(4, 16, 1000, CORRUGATION_PITCH_MM, (_, y) =>
    Math.round(127.5 - 127.5 * Math.cos(y * Math.PI * 2)),
  );

export const createProductMaterials = (
  colors: IProductColors,
  initial: ShellMode,
): IProductMaterials => {
  let mode = initial;
  const materials = new Map<string, THREE.MeshStandardMaterial>();
  const shells: THREE.MeshStandardMaterial[] = [];
  const textures: THREE.Texture[] = [];
  let edges: THREE.LineBasicMaterial | null = null;

  const keep = (texture: THREE.DataTexture): THREE.DataTexture => {
    textures.push(texture);
    return texture;
  };
  const applyShell = (material: THREE.MeshStandardMaterial): void => {
    const ghost = mode === 'ghost';
    material.transparent = ghost;
    material.opacity = ghost ? GHOST_OPACITY : 1;
    material.depthWrite = !ghost;
    material.needsUpdate = true;
  };

  const create = (kind: ProductMaterialKind, layer: string): THREE.MeshStandardMaterial => {
    const metal = (): THREE.MeshStandardMaterial =>
      new THREE.MeshStandardMaterial({
        color: new THREE.Color(colors.metal),
        metalness: 0.35,
        roughness: 0.55,
      });
    switch (kind) {
      case 'metal':
      case 'cover':
      case 'busbar':
        return metal();
      case 'perforated':
      case 'wire': {
        const material = metal();
        material.alphaMap = keep(kind === 'wire' ? mesh() : slots());
        // У сетки средняя непрозрачность мала: низкий порог, чтобы издали она не пропадала.
        material.alphaTest = kind === 'wire' ? 0.1 : 0.5;
        return material;
      }
      case 'pipe-smooth':
      case 'pipe-corrugated': {
        const material = new THREE.MeshStandardMaterial({
          color: colors.layer(layer).lerp(new THREE.Color(colors.background), 0.5),
          roughness: 0.7,
          side: THREE.DoubleSide,
        });
        if (kind === 'pipe-corrugated') {
          material.bumpMap = keep(rings());
          material.bumpScale = 2;
        }
        return material;
      }
      case 'cable':
        return new THREE.MeshStandardMaterial({ color: colors.layer(layer), roughness: 0.8 });
      case 'firebox':
        return new THREE.MeshStandardMaterial({
          color: new THREE.Color(colors.firebox),
          roughness: 0.9,
        });
    }
  };

  return {
    materialOf: (kind, layer) => {
      const colored = kind === 'cable' || kind === 'pipe-smooth' || kind === 'pipe-corrugated';
      const key = colored ? `${kind}|${layer}` : kind;
      const known = materials.get(key);
      if (known !== undefined) return known;
      const material = create(kind, layer);
      if (SHELL_KINDS.has(kind)) {
        shells.push(material);
        applyShell(material);
      }
      materials.set(key, material);
      return material;
    },
    edgeMaterial: () => {
      edges ??= new THREE.LineBasicMaterial({
        color: new THREE.Color(colors.firebox).multiplyScalar(0.45),
      });
      return edges;
    },
    // Без раннего выхода: `transparent` мог снять «рентген» просмотрщика.
    setShells: (next) => {
      mode = next;
      for (const material of shells) applyShell(material);
    },
    dispose: () => {
      for (const material of materials.values()) material.dispose();
      for (const texture of textures) texture.dispose();
      edges?.dispose();
    },
  };
};
