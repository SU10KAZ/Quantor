import type { CadDocumentSummaryRead, CadProjectSummaryRead } from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import {
  cadSummaryByDocument,
  documentWorkProgress,
  sectionWorkProgress,
} from './document-progress';

const docSummary = (
  documentId: string,
  overrides: Partial<CadDocumentSummaryRead> = {},
): CadDocumentSummaryRead => ({
  document_id: documentId,
  sheets_total: 4,
  sheets_done: 0,
  sheets_review: 0,
  sheets_running: 0,
  sheets_failed: 0,
  sheets_idle: 4,
  ...overrides,
});

describe('document-progress', () => {
  it('нетронутые документы и секции возвращают null', () => {
    expect(documentWorkProgress(null)).toBeNull();
    expect(documentWorkProgress(docSummary('d1'))).toBeNull();
    expect(
      documentWorkProgress(docSummary('d1', { sheets_running: 2, sheets_idle: 2 })),
    ).toBeNull();

    const map = cadSummaryByDocument({
      sheets_total: 4,
      sheets_done: 0,
      sheets_running: 0,
      sheets_failed: 0,
      sheets_idle: 4,
      documents_total: 1,
      documents: [docSummary('d1')],
    } satisfies CadProjectSummaryRead);

    expect(sectionWorkProgress(['d1', 'd2'], map)).toBeNull();
  });

  it('documentWorkProgress классифицирует success, warning и danger', () => {
    expect(
      documentWorkProgress(docSummary('d1', { sheets_total: 4, sheets_done: 4, sheets_idle: 0 })),
    ).toMatchObject({
      done: 4,
      total: 4,
      tone: 'success',
      label: '4/4',
    });

    expect(
      documentWorkProgress(docSummary('d1', { sheets_total: 10, sheets_done: 4, sheets_idle: 6 })),
    ).toMatchObject({
      done: 4,
      total: 10,
      tone: 'warning',
      label: '4/10',
    });

    expect(
      documentWorkProgress(
        docSummary('d1', { sheets_total: 5, sheets_done: 0, sheets_review: 2, sheets_idle: 3 }),
      ),
    ).toMatchObject({
      done: 0,
      total: 5,
      tone: 'warning',
      label: '0/5',
    });

    expect(
      documentWorkProgress(
        docSummary('d1', { sheets_total: 3, sheets_done: 0, sheets_failed: 2, sheets_idle: 1 }),
      ),
    ).toMatchObject({
      done: 0,
      total: 3,
      tone: 'danger',
      label: '0/3',
    });
  });

  it('sectionWorkProgress учитывает все альбомы раздела включая отсутствующие в сводке', () => {
    const byDocument = cadSummaryByDocument({
      sheets_total: 12,
      sheets_done: 8,
      sheets_running: 0,
      sheets_failed: 0,
      sheets_idle: 4,
      documents_total: 6,
      documents: [
        docSummary('d1', { sheets_total: 2, sheets_done: 2, sheets_idle: 0 }),
        docSummary('d2', { sheets_total: 2, sheets_done: 2, sheets_idle: 0 }),
        docSummary('d3', { sheets_total: 2, sheets_done: 2, sheets_idle: 0 }),
        docSummary('d4', { sheets_total: 2, sheets_done: 2, sheets_idle: 0 }),
        docSummary('d5', { sheets_total: 4, sheets_done: 0, sheets_idle: 4 }),
      ],
    });

    // 4 готовых из 10 альбомов (d6..d10 ещё не в сводке или без работы) -> 4/10 warning
    const ids = ['d1', 'd2', 'd3', 'd4', 'd5', 'd6', 'd7', 'd8', 'd9', 'd10'];
    expect(sectionWorkProgress(ids, byDocument)).toMatchObject({
      done: 4,
      total: 10,
      tone: 'warning',
      label: '4/10',
    });

    // Все 4 альбома готовы -> 4/4 success
    expect(sectionWorkProgress(['d1', 'd2', 'd3', 'd4'], byDocument)).toMatchObject({
      done: 4,
      total: 4,
      tone: 'success',
      label: '4/4',
    });

    // Только ошибки -> 0/2 danger
    const failedMap = new Map([
      ['f1', docSummary('f1', { sheets_total: 2, sheets_failed: 1, sheets_idle: 1 })],
    ]);
    expect(sectionWorkProgress(['f1', 'f2'], failedMap)).toMatchObject({
      done: 0,
      total: 2,
      tone: 'danger',
      label: '0/2',
    });
  });
});
