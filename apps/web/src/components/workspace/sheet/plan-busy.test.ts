import { describe, expect, it } from 'vitest';

import type { IWorkspaceCad } from '@/components/workspace/cad/useWorkspaceCad';

import { hasPlanDraft, planBusy } from './plan-busy';

const cadOf = (patch: object, side: object = {}): IWorkspaceCad =>
  ({
    capture: null,
    zoneCapture: null,
    styleCapture: null,
    zoneEdit: null,
    zoneSplit: null,
    side,
    ...patch,
  }) as unknown as IWorkspaceCad;

describe('начатое на плане', () => {
  it('ничего не начато', () => {
    expect(hasPlanDraft(cadOf({}))).toBe(false);
  });

  it.each(['capture', 'zoneCapture', 'styleCapture', 'zoneEdit', 'zoneSplit'])('%s', (key) => {
    expect(hasPlanDraft(cadOf({ [key]: {} }))).toBe(true);
  });

  it('рамка поставлена, замечание не отправлено: план свободен, но черновик есть', () => {
    const remark = cadOf({}, { view: { remarks: { draft: [0, 0, 1, 1] } } });
    const mask = cadOf({}, { monolith: { review: { drawing: false, draft: {} } } });
    for (const cad of [remark, mask]) {
      expect(planBusy(cad)).toBe(false);
      expect(hasPlanDraft(cad)).toBe(true);
    }
  });

  it('образцы стиля после Esc: режим закрыт, а расставленное осталось', () => {
    const style = (samples: object[]) => cadOf({}, { style: { samples } });
    expect(planBusy(style([{}]))).toBe(false);
    expect(hasPlanDraft(style([{}]))).toBe(true);
    expect(hasPlanDraft(style([]))).toBe(false);
  });
});
