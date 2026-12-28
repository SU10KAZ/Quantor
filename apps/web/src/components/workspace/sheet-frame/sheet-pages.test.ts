import type { CadMonolithSheetRead, SheetRead } from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import { pipelineOfSheet, pipelineSheet } from '@/components/workspace/cad/pipeline-fixtures';
import type { IWorkspaceCad } from '@/components/workspace/cad/useWorkspaceCad';
import type { ISourceSheetEntry } from '@/components/workspace/sources/useWorkspaceSources';
import { SOURCE_SHEET_NOTE, sourceBadge } from '@/lib/tender/sources';

import { sheetPagesOf, sheetTabsOf } from './sheet-pages';

/** Состояние листа-источника расчётов: лист без CAD и контуров, но взятый в расчёты. */

const SHEET = { id: 's2', page_index: 2, page_label: null, title: 'Штамп' } as SheetRead;

const SOURCES: ReadonlyMap<number, ISourceSheetEntry> = new Map([
  [
    2,
    {
      label: 'Секция 1',
      title: 'План сетей',
      badges: [sourceBadge('eom', 'plan')],
      views: [],
      calcs: 2,
    },
  ],
]);

const monolith = (status: string): CadMonolithSheetRead =>
  ({ page_index: 2, mask_status: status, has_masks: true }) as CadMonolithSheetRead;

const pagesOf = (
  sheet: Parameters<typeof pipelineOfSheet>[0],
  masks: CadMonolithSheetRead | null = null,
) =>
  sheetPagesOf({
    pages: [SHEET],
    pageIndex: 0,
    document: null,
    revision: null,
    pipeline: pipelineOfSheet(sheet),
    cad: {
      monolithSheetsByPageIndex: new Map(masks ? [[2, masks]] : []),
      monolithJobActive: false,
      bar: null,
    } as unknown as IWorkspaceCad,
    cadOn: true,
    shown: true,
    sources: SOURCES,
  });

describe('sheetPagesOf: лист-источник', () => {
  it('без CAD и контуров: «Взято в расчёты» и пояснение в окне обработки', () => {
    const { heading, process, list, taken } = pagesOf(null);
    expect(taken).toBe(true);
    expect(heading.status).toMatchObject({ label: 'Взято в расчёты: 2', tone: 'success' });
    expect(heading.detail).toBe(SOURCE_SHEET_NOTE);
    expect(process.detail).toBe(SOURCE_SHEET_NOTE);
    expect(heading.title).toBe('Секция 1');
    expect(sheetTabsOf(list, [1])[0]).toMatchObject({
      floorTitle: 'Секция 1',
      fullTitle: 'Секция 1',
    });
  });

  it('маска КР и CAD главнее расчётов', () => {
    expect(pagesOf(null, monolith('approved')).heading.status?.label).toBe('Принят');
    const cad = pagesOf(pipelineSheet());
    expect(cad.taken).toBe(false);
    expect(cad.heading.status?.label).toBe('Проверить');
    expect(cad.heading.detail).not.toBe(SOURCE_SHEET_NOTE);
  });
});
