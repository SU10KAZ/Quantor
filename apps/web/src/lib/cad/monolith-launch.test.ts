import type { CadMonolithRevisionRead } from '@quantor/api-client';
import { expect, it } from 'vitest';

import { monolithLaunch } from './monolith-launch';

const report = (patch: Partial<CadMonolithRevisionRead>) =>
  ({
    total_sheets: 3,
    approved_count: 0,
    edited_sheets: 2,
    published_job_id: 'j1',
    published_stage_mode: 'auto_masks',
    current_generator_version: 'cad_monolith.v0.24',
    latest_job: null,
    ...patch,
  }) as CadMonolithRevisionRead;

it('до запуска говорит, что из решений человека останется, а что нет', () => {
  for (const mode of ['auto_masks', 'mask_snapshot'] as const) {
    const launch = monolithLaunch(report({ published_stage_mode: mode }), true);
    expect(launch.blocked).toBeNull();
    const text = launch.warnings.join('\n');
    expect(text).toContain('отметками проверки: 2. Замечания и рамки сохранятся');
    expect(text).toContain('Высоты и толщины, заданные вручную в «Здании»');
    expect(text).toContain('не переносятся');
  }
});

it('принятые листы не перезаписываются: сначала их возвращают на проверку', () => {
  expect(monolithLaunch(report({ approved_count: 3 }), true).blocked).toContain(
    'Принято листов: 3',
  );
});
