import { expect, it } from 'vitest';

import { DEFAULT_MONOLITH_VISIBLE_LAYERS } from '@/lib/cad/monolith-painter';

import { createReviewPainter, type ReviewPaintData } from './mask-comparison';

it('после поворота листа учитывает обе границы при панораме и сохраняет видимые марки', () => {
  const mask = (y: number) => ({
    id: 'm',
    element_class: 'slab',
    polygons_pt: [
      [
        [
          [20, y],
          [50, y],
          [50, y + 40],
          [20, y + 40],
        ],
      ],
    ],
  });
  const data: ReviewPaintData = {
    original: mask(60),
    masks: {
      revision_id: 'r',
      page_index: 1,
      sheet_kind: 'plan',
      mask_status: 'ready',
      page_size_pt: [200, 100],
      rotation: 90,
      window_pt: null,
      elements: [mask(40)],
      depth_groups: [
        { bounds_pt: [10, 70, 30, 80], thickness_mm: 200, owners: [], rows: [], nearby: [] },
      ],
    },
    visibleLayers: { ...DEFAULT_MONOLITH_VISIBLE_LAYERS, depth_label: true },
  };
  const placement = { x: 0, y: 0, width: 400, height: 200, rotation: 90 } as const;
  const comparison = createReviewPainter(data, { clear: true });
  const one = createReviewPainter({ ...data, original: undefined }, { clear: true });
  const strip = (x: number, y: number) => [{ x, y, width: 2, height: 2 }];
  expect(comparison.touches(placement, 1, strip(200, 60))).toBe(true);
  expect(one.touches(placement, 1, strip(200, 60))).toBe(false);
  expect(comparison.touches(placement, 1, strip(320, 60))).toBe(true);
  expect(comparison.touches(placement, 1, strip(20, 140))).toBe(true);
  expect(comparison.touches(placement, 1, strip(50, 90))).toBe(false);
});
