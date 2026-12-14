import type { CadMonolithMaskElementRead } from '@quantor/api-client';
import { expect, it } from 'vitest';

import { maskLinks, maskRect, resolveMaskLink } from './mask-review';

const fragment: CadMonolithMaskElementRead = {
  id: '2.2:review:31',
  element_class: 'review',
  details: {
    view: '2.2',
    index: 0,
    peers: [
      ['2.2', 0],
      ['3.1', 2],
    ],
  },
  polygons_pt: [
    [
      [
        [20, 10],
        [50, 10],
        [50, 30],
        [20, 10],
      ],
    ],
  ],
};

it('переходит по индексу внутри вида, не путая фрагменты с вертикалями и соседними видами', () => {
  const [link] = maskLinks(fragment);
  const right = { ...fragment, id: '3.1:review:3', details: { view: '3.1', index: 2 } };
  const elements = [
    { ...right, element_class: 'column', details: { ...right.details, classification: {} } },
    { ...right, details: { view: '3.2', index: 2 } },
    right,
  ];
  expect(resolveMaskLink(elements, link!.target)).toBe(right);
  expect(
    resolveMaskLink([...elements, { ...right, id: 'duplicate' }], link!.target),
  ).toBeUndefined();
});

it('центрирует фрагмент на визуально повёрнутой странице', () => {
  const rect = maskRect(
    {
      revision_id: 'r',
      page_index: 2,
      elements: [fragment],
      sheet_kind: 'horizontal',
      mask_status: 'needs_review',
      rotation: 90,
      page_size_pt: [200, 100],
      window_pt: null,
    },
    fragment,
  )!;
  expect(rect.x + rect.width / 2).toBeCloseTo(0.9);
  expect(rect.y + rect.height / 2).toBeCloseTo(0.35);
});
