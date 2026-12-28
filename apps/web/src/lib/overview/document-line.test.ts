import type { DocumentRead, DocumentRevisionRead } from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import { documentLine } from './document-line';

const document = (kind: DocumentRead['document_kind'] = 'pdf'): DocumentRead => ({
  id: 'd1',
  project_id: 'p1',
  display_name: 'АР1.pdf',
  discipline: null,
  document_kind: kind,
  include_in_calc: true,
  include_in_calc_override: null,
  created_at: '2026-09-01T10:00:00Z',
  updated_at: '2026-09-01T10:00:00Z',
});

const revision = (patch: Partial<DocumentRevisionRead> = {}): DocumentRevisionRead => ({
  id: 'r1',
  document_id: 'd1',
  revision_label: null,
  source_filename: 'АР1.pdf',
  source_mime: 'application/pdf',
  source_size: 1,
  source_sha256: '0',
  processing_status: 'unprocessed',
  processing_error_code: null,
  geometry_status: 'ready',
  geometry_error_code: null,
  sheet_count: 62,
  source_metadata: {},
  created_at: '2026-09-01T10:00:00Z',
  ...patch,
});

const counts = (done: number, review: number, failed = 0) => ({
  document_id: 'd1',
  sheets_total: done + review + failed,
  sheets_done: done,
  sheets_review: review,
  sheets_failed: failed,
  sheets_running: 0,
  sheets_idle: 0,
});

describe('строка документа', () => {
  it('число планов и самое важное состояние', () => {
    expect(documentLine(document(), revision(), counts(20, 3, 1))).toEqual({
      size: '24 плана',
      sheets: { state: 'failed', text: 'Ошибка: 1' },
      file: null,
    });
  });

  it('все листы в одном состоянии - без числа', () => {
    expect(documentLine(document(), revision(), counts(24, 0)).sheets?.text).toBe('Приняты');
  });

  it('планов нет - число листов файла', () => {
    expect(documentLine(document(), revision(), null)).toEqual({
      size: '62 листа',
      sheets: null,
      file: null,
    });
  });

  it('подготовка листов и её отказ видны, готовый файл - нет', () => {
    const line = documentLine(
      document(),
      revision({ geometry_status: 'failed', sheet_count: 0 }),
      null,
    );
    expect(line).toMatchObject({ size: null, file: { tone: 'danger' } });
    expect(documentLine(document('revit'), revision({ sheet_count: 0 }), null).file?.label).toBe(
      'На хранении',
    );
  });

  it('версии файла ещё не пришли - утверждать нечего', () => {
    expect(documentLine(document(), null, null)).toEqual({ size: null, sheets: null, file: null });
  });
});
