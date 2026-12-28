import type { CadMonolithSheetRead } from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { pipelineSheet } from '@/components/workspace/cad/pipeline-fixtures';
import { sheetNameOf } from '@/components/workspace/sheet-frame/sheet-names';
import { sheetGroupOf } from '@/components/workspace/SheetList';
import { sheetTitle } from '@/lib/overview/floor-groups';
import { SHEET_STATUS } from '@/lib/sheet-status';

import { CadPipelineSheetRow } from './CadPipelineSheetRow';

const KR: CadMonolithSheetRead = {
  id: 'm1',
  revision_id: 'r1',
  page_index: 2,
  title: 'Плита перекрытия',
  sheet_kind: 'horizontal',
  extraction_mode: 'revit_raster_tiles',
  elevation_m: 3.3,
  building_keys: ['К1'],
  has_masks: true,
  mask_status: 'approved',
  qa_notes: [],
  counts: {},
  areas_m2: { slab: 420.5 },
  updated_at: '2026-12-07T10:00:00Z',
};

const openRow = (monolith: CadMonolithSheetRead | null, volumeRunning = false) => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ul>
        <CadPipelineSheetRow
          projectId="p1"
          revisionId="r1"
          position={3}
          sheet={pipelineSheet({ state: 'idle', convert: null, views: [] })}
          monolith={monolith}
          volumeRunning={volumeRunning}
          selected={false}
          selectable
          onSelectedChange={vi.fn()}
        />
      </ul>
    </QueryClientProvider>,
  );
  const toggle = screen.getAllByRole('button').find((node) => node.hasAttribute('aria-controls'));
  if (!toggle) throw new Error('Нет кнопки раскрытия строки');
  fireEvent.click(toggle);
};

describe('CadPipelineSheetRow: раскрытая строка', () => {
  it('лист тома КР не предлагает построение АР', () => {
    openRow(KR);
    expect(screen.getByText(/Лист КР строится вместе со всем томом/)).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Шаги листа' })).not.toBeInTheDocument();
  });

  it('лист АР показывает шаги как прежде', () => {
    openRow(null);
    expect(screen.getByRole('list', { name: 'Шаги листа' })).toBeInTheDocument();
    expect(screen.queryByText(/Лист КР строится/)).not.toBeInTheDocument();
  });
});

describe('CadPipelineSheetRow: лист тома КР назван так же, как в списке листов и на «Обзоре»', () => {
  it.each([
    ['approved', true, false, 'Принят'],
    ['ready', true, false, 'Проверить'],
    ['needs_review', true, true, 'Проверить'],
    ['failed', false, true, 'Ошибка'],
    ['pending', false, true, 'Считается'],
    ['pending', false, false, 'Не посчитан'],
  ] as const)('%s, контуры: %s, том считается: %s - «%s»', (status, hasMasks, running, word) => {
    openRow({ ...KR, mask_status: status, has_masks: hasMasks }, running);
    expect(screen.getByText(word)).toBeInTheDocument();
    const group = sheetGroupOf({
      id: 's1',
      index: 1,
      label: null,
      state: null,
      monolith: { status, hasMasks, volumeRunning: running },
    });
    expect(SHEET_STATUS[group].label).toBe(word);
  });

  it('штампа нет: имя - из строки КР', () => {
    openRow(KR);
    const title = 'Плита перекрытия';
    expect(screen.getByText(title)).toBeInTheDocument();
    expect(sheetNameOf({ index: 1, label: null, title }).short).toBe(title);
    expect(sheetTitle({ title, page_index: 1 })).toBe(title);
  });
});
