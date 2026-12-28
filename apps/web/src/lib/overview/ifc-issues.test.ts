import { describe, expect, it } from 'vitest';
import { ifcIssues } from './ifc-issues';

const page = {
  revision_id: 'r',
  document_id: 'd',
  sheet_id: null,
  section: 'kr',
  page_index: 7,
  title: 'Технический этаж',
  state: 'review',
} as const;
const names = new Map([['d', 'КР.pdf']]);
describe('Листы перед выгрузкой IFC', () => {
  it('объединяет виды одной страницы, сохраняет причину и адрес PDF', () => {
    const rows = ifcIssues(
      [page, { ...page, revision_id: 'other' }],
      names,
      {
        revisionId: 'r',
        storeys: [{ page: 8, gaps: [{ count: 1, reason: 'Верх не найден', volumeM3: null }] }],
        notBuilt: [
          { page: 8, key: '8', partial: true, reasons: ['Схема «техническая» без контуров'] },
          { page: 8, key: '8.2', partial: true, reasons: ['Высота не задана'] },
        ],
      },
      'КР.pdf',
    );
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({
      kind: 'missing',
      page_index: 7,
      revision_id: 'r',
      title: page.title,
    });
    expect(rows[0]?.reasons).toHaveLength(3);
    expect(rows[0]?.action).toContain('область схемы');
  });
  it('сохраняет неполные принятые страницы и пропуски вне сводки', () => {
    const rows = ifcIssues(
      [{ ...page, state: 'done' }],
      names,
      {
        revisionId: 'r',
        storeys: [],
        notBuilt: [
          { key: '8', page: 8, partial: true, reasons: ['Без высоты'] },
          { key: '22', page: 22, partial: false, reasons: ['Масштаб вида неоднозначен'] },
        ],
      },
      'КР.pdf',
    );
    expect(rows.map((r) => r.page_index)).toEqual([21, 7]);
    expect(rows[0]?.action).toContain('Откалибруйте');
  });
  it('в проекте сначала ошибки, затем проверка, без дублей и готовых листов', () => {
    const rows = ifcIssues(
      [
        page,
        page,
        { ...page, page_index: 0, state: 'done' },
        { ...page, page_index: 1, state: 'failed' },
      ],
      names,
    );
    expect(rows.map((r) => r.kind)).toEqual(['failed', 'review']);
  });
});
