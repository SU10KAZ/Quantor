import type { CadMonolithMaskElementRead, CadMonolithSheetMasksRead } from '@quantor/api-client';

import {
  beamSections,
  ledgeShell,
  nominalShell,
  spanPreviews,
  plateDatum,
  type BeamSection,
  type SheetEvidence,
} from './beam-sections';
import type { Point2 } from './building3d-geometry';
import type { ScenePlan } from './building-viewer-geometry';
import {
  classifyMonolithLayer,
  normalizeMonolithPoint,
  type MonolithLayerKey,
} from './monolith-painter';

type Layers = Readonly<Record<MonolithLayerKey, boolean>>;
type Part = { id: string; rings: Point2[][] };
const STRUCTURES = new Set<MonolithLayerKey>(['slab', 'column', 'wall', 'vertical', 'beam']);
export const SHEET_WITH_BEAMS = 'Лист с балками';
export const UNASSIGNED_BEAMS = 'Балки без привязки';

export function maskView(masks: CadMonolithSheetMasksRead, element: CadMonolithMaskElementRead) {
  const view = element.details?.view;
  // У балки без roi может не быть view. Не приписываем её первому виду или этажу.
  if (view == null && classifyMonolithLayer(element.element_class) === 'beam')
    return UNASSIGNED_BEAMS;
  return typeof view === 'string' && view.startsWith(`${masks.page_index}.`) ? view : undefined;
}

export function sheetViews(masks: CadMonolithSheetMasksRead): string[] {
  const views = new Set<string>();
  for (const element of masks.elements) {
    const view = maskView(masks, element);
    if (view && STRUCTURES.has(classifyMonolithLayer(element.element_class))) views.add(view);
  }
  // Старые публикации: плита с номером вида, балки только в координатах PDF.
  // Совмещаем их на схеме всего листа, не приписывая балки этажу или виду сборки.
  if (views.size === 2 && views.has(UNASSIGNED_BEAMS)) return [SHEET_WITH_BEAMS, ...views];
  return [...views];
}

// В выдаче встречаются как замкнутые кольца, так и открытые. Неверный полигон
// пропускаем целиком вместе с отверстиями, сохраняя остальные части маски.
function polygonRings(poly: number[][][], width: number, height: number, rotation: number) {
  const rings: Point2[][] = [];
  for (const ring of poly) {
    const points: Point2[] = [];
    for (const [x, y] of ring) {
      if (x === undefined || y === undefined || !Number.isFinite(x + y)) return null;
      const [u, v] = normalizeMonolithPoint(x, y, width, height, rotation);
      points.push([u * width, -v * height]);
    }
    const first = points[0];
    const last = points.at(-1);
    if (!first || !last) return null;
    if (first[0] === last[0] && first[1] === last[1]) points.pop();
    if (points.length < 3) return null;
    const area = points.reduce((sum, [x, y], i) => {
      const [a, b] = points[(i + 1) % points.length]!;
      return sum + x * b - y * a;
    }, 0);
    if (!area || !Number.isFinite(area)) return null;
    rings.push(points);
  }
  return rings;
}

/**
 * План листа в метрах при подтверждённом масштабе. Сечения не меняют
 * маски, результат расчёта или связь между видами и этажами.
 */
export function schematicPlan(
  masks: CadMonolithSheetMasksRead,
  view: string,
  layers: Layers,
  beamsOnly = false,
  evidence: SheetEvidence = {},
): (ScenePlan & { sections: ReadonlyMap<string, BeamSection> }) | null {
  const [width, height] = masks.page_size_pt;
  if (!width || !height || width < 0 || height < 0 || !Number.isFinite(width + height)) return null;
  const slabs: Part[] = [];
  const verticals: Part[] = [];
  const beams: Part[] = [];
  const sources: CadMonolithMaskElementRead[] = [];
  let left = Infinity,
    bottom = Infinity,
    right = -Infinity,
    top = -Infinity;
  const whole = view === SHEET_WITH_BEAMS && sheetViews(masks).includes(view);
  for (const element of masks.elements) {
    const source = maskView(masks, element);
    if (!source || (!whole && source !== view)) continue;
    const key = classifyMonolithLayer(element.element_class);
    if (!layers[key] || !STRUCTURES.has(key)) continue;
    if (key === 'beam') sources.push(element);
    const parts = key === 'slab' ? slabs : key === 'beam' ? beams : verticals;
    // Вертикаль вне сетки осей в 3D не берём, как и в сборке корпуса.
    if (parts === verticals && element.details?.outside_grid === true) continue;
    for (const poly of element.polygons_pt) {
      const rings = polygonRings(poly, width, height, masks.rotation);
      if (!rings?.[0]) continue;
      for (const [a, b] of rings[0]) {
        left = Math.min(left, a);
        bottom = Math.min(bottom, b);
        right = Math.max(right, a);
        top = Math.max(top, b);
      }
      if (!beamsOnly || key === 'beam') parts.push({ id: element.id, rings });
    }
  }
  if (!(left < right && bottom < top)) return null;
  if (beamsOnly && !beams.length) return null;
  const extent = Math.max(right - left, top - bottom);
  const metric =
    masks.scale_confirmed &&
    masks.mm_per_pt &&
    masks.mm_per_pt > 0 &&
    Number.isFinite(masks.mm_per_pt)
      ? masks.mm_per_pt / 1000
      : undefined;
  const scale = metric ?? 50 / extent;
  const span = scale * extent;
  const single =
    sheetViews(masks).filter((v) => v !== UNASSIGNED_BEAMS && v !== SHEET_WITH_BEAMS).length === 1;
  const plate = metric && single ? plateDatum(masks, evidence.floor, evidence.cuts) : undefined;
  const sections = metric
    ? beamSections(masks, sources, plate, evidence.cuts ?? [])
    : new Map<string, BeamSection>();
  if (plate && metric && evidence.cuts && sources.length)
    beams.push(...spanPreviews(masks, sources, sections, plate, evidence.cuts, metric * 1000));
  const ring = (points: Point2[]) =>
    points.map(([x, y]): Point2 => [
      (x - (left + right) / 2) * scale,
      (y - (bottom + top) / 2) * scale,
    ]);
  const profiles = (parts: Part[], elevation: number) =>
    parts.map(({ id, rings: [shell, ...holes] }) => ({
      id,
      shell: ring(shell ?? []),
      holes: holes.map(ring),
      top: elevation,
    }));
  const basis = plate?.top ?? 0;
  const wallTop = verticals.length
    ? plate && evidence.floor?.vertical_top_mm != null
      ? (evidence.floor.vertical_top_mm - basis) / 1000
      : span * 0.075
    : 0;
  const slabBottom = slabs.length ? (plate ? -plate.thickness / 1000 : -span * 0.007) : 0;
  const levels = profiles(slabs, 0);
  const maskBeams = profiles(beams, slabBottom).flatMap<
    (typeof levels)[number] & { depth: number | null }
  >((beam) => {
    const section = sections.get(beam.id);
    // При известном масштабе не придаём неизвестному сечению произвольную высоту.
    if (!section)
      return metric ? [{ ...beam, top: 0, depth: null }] : [{ ...beam, depth: span * 0.015 }];
    const shell = section.range ? beam.shell : nominalShell(beam.shell, section.width);
    const top = section.top === undefined ? 0 : (section.top - basis) / 1000;
    const base = { ...beam, shell, top, depth: section.height / 1000 };
    if (!section.step || beam.holes.length) return [base];
    const edge = ledgeShell(shell, section.step.width);
    const depth = section.step.height / 1000;
    return edge.length < 3 ? [base] : [base, { ...base, shell: edge, depth, top: top + depth }];
  });
  const volumeTop = maskBeams.reduce((high, b) => Math.max(high, b.top), wallTop);
  const volumeBottom = maskBeams.reduce(
    (low, b) => Math.min(low, b.top - (b.depth ?? 0)),
    slabBottom,
  );

  return {
    sections,
    zCenterMm: basis,
    cameraKey: `masks:${view}:${beamsOnly ? 'beams' : 'all'}`,
    labels: [],
    size: {
      width: (right - left) * scale,
      depth: (top - bottom) * scale,
      height: volumeTop - volumeBottom,
    },
    floors: [
      {
        key: view,
        floor: { base_z_mm: basis },
        slabTop: 0,
        slabBottom,
        wallTop,
        volumeTop,
        maskVerticals: profiles(verticals, wallTop),
        maskBeams,
        hideSlab: !levels.length,
        shell: levels[0]?.shell ?? [],
        levels,
        walls: [],
        windows: [],
      },
    ],
  };
}
