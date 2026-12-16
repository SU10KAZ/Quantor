import type { CadMaskSourceRead, CadVolumeAssemblyRead } from '@quantor/api-client';
import { expect, it } from 'vitest';

import { volumeAssembly } from './volume-assembly';
import { sitePlan } from './mask-site';

it('различает одинаковые номера листов и отклоняет устаревшие привязки', () => {
  const sources: CadMaskSourceRead[] = ['a', 'b'].map((job) => ({
    job_id: job,
    revision_id: `pdf-${job}`,
    sha256: job.repeat(64),
    filename: 'План.pdf',
    sheets: [],
  }));
  const assembly: CadVolumeAssemblyRead = {
    reference: 'a:5.1',
    grid: '3',
    levels: [],
    views: {},
  };
  for (const [i, source] of sources.entries()) {
    const key = `${source.job_id}:5.1`;
    assembly.views[key] = {
      job_id: source.job_id,
      revision_id: source.revision_id,
      masks_sha256: source.sha256,
      pdf_sha256: 'c'.repeat(64),
      view: '5.1',
      offset_mm: [0, 0],
      size_pt: [100, 100],
      mm_per_pt: 50,
      pdf_turn: 0,
      geometry: {
        slabs_m: [
          [
            [
              [0, 0],
              [4, 0],
              [0, 4],
              [0, 0],
            ],
          ],
        ],
        verticals_m: [
          [
            [
              [1, 1],
              [2, 1],
              [1, 2],
              [1, 1],
            ],
          ],
        ],
        residual_mm: 0,
      },
    };
    assembly.levels.push({
      grid: '3',
      view: key,
      floor: i + 1,
      top_mm: i * 3000,
      thickness_mm: 200,
      vertical_top_mm: i === 0 ? 2800 : null,
      holes: 0,
      area_m2: 8,
      volume_m3: 1.6,
      section_page: null,
    });
  }
  const joined = volumeAssembly(assembly, sources);
  if (!joined) throw new Error('Нет сборки');
  const { site, origins } = joined;
  expect(site.levels.map((row) => origins.get(row.slab_view)?.revision_id)).toEqual([
    'pdf-a',
    'pdf-b',
  ]);
  expect(sitePlan(site, 'all', 'both', null)).not.toBeNull();
  assembly.levels[0]!.vertical_top_mm = null;
  assembly.levels[0]!.contact_hold = 'Плита этажа 2, след 1: нет пересечения по площади';
  const held = volumeAssembly(assembly, sources)?.site.levels[0];
  expect(held?.vertical_top_mm).toBeNull();
  expect(held?.note).toContain('Высота снята. Плита этажа 2, след 1');
  expect(volumeAssembly(assembly, sources.slice(1))).toBeUndefined();
  expect(
    volumeAssembly(
      assembly,
      sources.map((s) => ({ ...s, sha256: 'x'.repeat(64) })),
    ),
  ).toBeUndefined();
});
