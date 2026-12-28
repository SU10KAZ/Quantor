import type { CadQueueItemRead, DocumentRevisionRead } from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import { cadActivityByDocument, mergeDocumentActivity } from './document-activity';

const queueItem = (overrides: Partial<CadQueueItemRead> = {}): CadQueueItemRead => ({
  job_id: 'j-1',
  job_type: 'cad_pdf_convert',
  status: 'queued',
  revision_id: 'rev-1',
  document_id: 'doc-1',
  document_name: 'АР План.pdf',
  pages: [0],
  created_at: '2026-11-12T10:00:00Z',
  started_at: null,
  finished_at: null,
  attempt: 1,
  max_attempts: 3,
  ahead: null,
  error_code: null,
  ...overrides,
});

const revision = (overrides: Partial<DocumentRevisionRead> = {}): DocumentRevisionRead => ({
  id: 'rev-1',
  document_id: 'doc-1',
  revision_label: null,
  source_filename: 'АР План.pdf',
  source_mime: 'application/pdf',
  source_size: 1000,
  source_sha256: 'a'.repeat(64),
  processing_status: 'unprocessed',
  processing_error_code: null,
  geometry_status: 'ready',
  geometry_error_code: null,
  sheet_count: 1,
  source_metadata: {},
  created_at: '2026-11-12T10:00:00Z',
  ...overrides,
});

describe('document-activity', () => {
  it('пустой или завершённый список возвращает пустую карту', () => {
    expect(cadActivityByDocument(null).size).toBe(0);
    expect(cadActivityByDocument([]).size).toBe(0);
    expect(
      cadActivityByDocument([
        queueItem({ status: 'succeeded' }),
        queueItem({ job_id: 'j-2', status: 'failed' }),
        queueItem({ job_id: 'j-3', status: 'cancelled' }),
        queueItem({ job_id: 'j-4', status: 'running', document_id: null }),
      ]).size,
    ).toBe(0);
  });

  it('агрегирует выполняемые и ожидающие задания по документу', () => {
    const map = cadActivityByDocument([
      queueItem({ job_id: 'j-1', document_id: 'doc-1', status: 'running', job_type: 'cad_walls' }),
      queueItem({
        job_id: 'j-2',
        document_id: 'doc-1',
        status: 'running',
        job_type: 'cad_pdf_convert',
      }),
      queueItem({ job_id: 'j-3', document_id: 'doc-1', status: 'queued', job_type: 'cad_zones' }),
      queueItem({ job_id: 'j-4', document_id: 'doc-2', status: 'queued', job_type: 'cad_walls' }),
      queueItem({ job_id: 'j-5', document_id: 'doc-2', status: 'queued', job_type: 'cad_walls' }),
    ]);

    expect(map.get('doc-1')).toEqual({
      running: 2,
      queued: 1,
      label: 'Выполняется: Конструкции, Контуры чертежа · в очереди ещё 1',
    });
    expect(map.get('doc-2')).toEqual({
      running: 0,
      queued: 2,
      label: 'В очереди: Конструкции (2)',
    });
  });

  it('mergeDocumentActivity учитывает extracting, pending и importing на ревизии', () => {
    expect(mergeDocumentActivity(null, revision())).toBeNull();

    expect(mergeDocumentActivity(null, revision({ geometry_status: 'extracting' }))).toEqual({
      running: 1,
      queued: 0,
      label: 'Подготовка листов',
    });

    expect(mergeDocumentActivity(null, revision({ geometry_status: 'pending' }))).toEqual({
      running: 0,
      queued: 1,
      label: 'Подготовка листов в очереди',
    });

    expect(
      mergeDocumentActivity(
        { running: 1, queued: 0, label: 'Выполняется: Контуры чертежа' },
        revision({ processing_status: 'importing' }),
      ),
    ).toEqual({
      running: 2,
      queued: 0,
      label: 'Выполняется: Контуры чертежа · Импорт',
    });
  });
});
