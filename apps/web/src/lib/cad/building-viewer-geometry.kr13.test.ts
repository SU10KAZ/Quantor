import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import { expect, it } from 'vitest';

import { buildViewerPlan } from './building-viewer-geometry';

const shell = [
  [0, 0],
  [5000, 0],
  [5000, 200],
  [0, 200],
];

it.each(['default', 'derived_stack'] as const)(
  'КР13: габарит %s не замещает неизвестный верх при повторном построении',
  (source) => {
    const level: CadBuilding3dFloorRead = {
      job_id: 'job',
      revision_id: 'revision',
      document_id: 'document',
      page_index: 14,
      view: 1,
      label: 'Этаж',
      elevation_known: true,
      base_z_mm: 1000,
      floor_z_mm: 1000,
      floor_height_mm: source === 'default' ? 3000 : 3600,
      floor_height_known: false,
      floor_height_source: source,
      slab_thickness_mm: 200,
      slab_thickness_known: true,
      outline: shell,
      outline_source: 'bbox',
      bbox: [0, 0, 5000, 200],
      corps: null,
      section: null,
      group_key: 'none',
      group_label: 'Без группы',
      offset_mm: [0, 0],
      alignment: 'reference',
      alignment_axes: [],
      alignment_message: null,
      walls: [
        { id: 'unknown', kind: 'masonry', shell, height_pending: true, top_mm: null },
        { id: 'manual', kind: 'masonry', shell, height_pending: false, top_mm: 3450 },
      ],
    };
    const plan = buildViewerPlan([level]);
    const floor = plan?.floors[0];
    expect(floor?.walls.map((wall) => wall.id)).toEqual(['manual']);
    expect(floor?.walls[0]?.top).toBeCloseTo((floor?.slabTop ?? 0) + 2.45);
    expect(buildViewerPlan([level])).toEqual(plan);
    expect(level.walls).toHaveLength(2);
    const empty = buildViewerPlan([{ ...level, walls: level.walls?.slice(0, 1) ?? [] }]);
    expect(empty?.floors[0]?.walls).toEqual([]);
    expect(empty?.size).toEqual(plan?.size);
  },
);
