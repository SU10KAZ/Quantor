import type { DocumentRead } from '@quantor/api-client';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { collapsedKey, DocumentSections } from './DocumentSections';

const doc = (
  id: string,
  name: string,
  kind: DocumentRead['document_kind'] = 'pdf',
  includeInCalc = true,
): DocumentRead => ({
  id,
  project_id: 'p-1',
  display_name: name,
  discipline: null,
  document_kind: kind,
  include_in_calc: includeInCalc,
  include_in_calc_override: null,
  created_at: '2026-09-01T10:00:00Z',
  updated_at: '2026-09-01T10:00:00Z',
});

const DOCS = [
  doc('1', 'М-П-АР1.1_ver5.pdf'),
  doc('2', 'М-П-АР1.1_ver5.zip', 'recognized_package'),
  doc('3', 'М-П-ИОС2.1_ver4.pdf'),
  doc('4', 'М-П-ИОС2.2_ver4.pdf'),
  doc('5', 'Письмо.pdf'),
  doc('6', 'Одинокий.zip', 'recognized_package'),
];

const renderSections = () =>
  render(<DocumentSections projectId="p-1" documents={DOCS} revisionsOf={() => null} />);

describe('документы по разделам', () => {
  beforeEach(() => window.localStorage.clear());

  it('клик по строке выбирает документ, выбранный отмечен', async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    const { rerender } = render(
      <DocumentSections
        projectId="p-1"
        documents={DOCS}
        revisionsOf={() => null}
        selectedId="3"
        onSelect={onSelect}
      />,
    );

    expect(screen.getByRole('button', { name: 'М-П-ИОС2.1_ver4.pdf' })).toHaveAttribute(
      'aria-current',
      'true',
    );
    expect(screen.getByRole('button', { name: 'М-П-ИОС2.2_ver4.pdf' })).not.toHaveAttribute(
      'aria-current',
    );

    await user.click(screen.getByRole('button', { name: 'М-П-ИОС2.2_ver4.pdf' }));
    expect(onSelect).toHaveBeenCalledWith('4');

    rerender(
      <DocumentSections
        projectId="p-1"
        documents={DOCS}
        revisionsOf={() => null}
        selectedId="4"
        onSelect={onSelect}
      />,
    );
    expect(screen.getByRole('button', { name: 'М-П-ИОС2.2_ver4.pdf' })).toHaveAttribute(
      'aria-current',
      'true',
    );
  });

  it('«Открыть» ведёт в рабочую область и документ не выбирает', async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    render(
      <DocumentSections
        projectId="p-1"
        documents={[DOCS[4] as DocumentRead]}
        revisionsOf={() => ({
          total: 1,
          items: [
            {
              id: 'rev-5',
              document_id: '5',
              revision_label: null,
              source_filename: 'Письмо.pdf',
              source_mime: 'application/pdf',
              source_size: 1000,
              source_sha256: 'a'.repeat(64),
              processing_status: 'unprocessed',
              processing_error_code: null,
              geometry_status: 'ready',
              geometry_error_code: null,
              sheet_count: 1,
              source_metadata: {},
              created_at: '2026-09-01T10:00:00Z',
            },
          ],
        })}
        onSelect={onSelect}
      />,
    );

    const open = screen.getByRole('link', { name: 'Открыть Письмо.pdf' });
    expect(open).toHaveAttribute('href', '/projects/p-1/workspace?revision=rev-5');
    open.addEventListener('click', (event) => event.preventDefault());
    await user.click(open);
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('заголовки групп с числом документов, пакет привязан к PDF', () => {
    renderSections();

    const ar = screen.getByRole('button', { name: /Архитектурные решения/ });
    expect(ar).toHaveTextContent('1');
    expect(ar).toHaveAttribute('aria-expanded', 'true');
    expect(
      screen.getByRole('button', { name: /Водоснабжение и пожаротушение \(ИОС2\)/ }),
    ).toHaveTextContent('2');
    expect(screen.getByRole('button', { name: /Прочее/ })).toHaveTextContent('1');
    expect(screen.getByRole('button', { name: /Пакеты распознавания/ })).toHaveTextContent('1');

    // ZIP с PDF не имеет своей строки, а у PDF есть пометка.
    expect(screen.queryByText('М-П-АР1.1_ver5.zip')).not.toBeInTheDocument();
    expect(screen.getByText(/пакет распознавания/)).toBeInTheDocument();
    expect(screen.getByText('Одинокий.zip')).toBeInTheDocument();
  });

  it('группа сворачивается и состояние запоминается по проекту', async () => {
    const user = userEvent.setup();
    renderSections();

    const button = screen.getByRole('button', { name: /Водоснабжение/ });
    await user.click(button);

    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('М-П-ИОС2.1_ver4.pdf')).not.toBeInTheDocument();
    expect(window.localStorage.getItem(collapsedKey('p-1'))).toBe('["ios2"]');
  });

  it('свёрнутое состояние восстанавливается', () => {
    window.localStorage.setItem(collapsedKey('p-1'), '["ios2"]');
    renderSections();

    expect(screen.getByRole('button', { name: /Водоснабжение/ })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    const ar = screen.getByRole('region', { name: 'Архитектурные решения' });
    expect(within(ar).getByText('М-П-АР1.1_ver5.pdf')).toBeInTheDocument();
  });

  it('повреждённое хранилище не ломает список', () => {
    window.localStorage.setItem(collapsedKey('p-1'), '{не json');
    renderSections();

    expect(screen.getByRole('button', { name: /Архитектурные решения/ })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });

  it('пробрасывает onToggleCalc и togglingId в строки документов', async () => {
    const user = userEvent.setup();
    const onToggleCalc = vi.fn();
    render(
      <DocumentSections
        projectId="p-1"
        documents={[
          doc('1', 'М-П-АР1.1_ver5.pdf', 'pdf', true),
          doc('5', 'Письмо.pdf', 'pdf', false),
        ]}
        revisionsOf={() => null}
        onToggleCalc={onToggleCalc}
        togglingId="5"
      />,
    );

    const removeBtn = screen.getByRole('button', { name: 'Убрать М-П-АР1.1_ver5.pdf из расчёта' });
    const includeBtn = screen.getByRole('button', { name: 'Включить Письмо.pdf в расчёт' });
    expect(removeBtn).toBeEnabled();
    expect(includeBtn).toBeDisabled();

    await user.click(removeBtn);
    expect(onToggleCalc).toHaveBeenCalledWith('1', false);
  });

  it('показывает индикатор активности в строке альбома и на заголовке секции без искажения текста', () => {
    const activityByDocument = new Map([
      ['1', { running: 1, queued: 0, label: 'Выполняется: Контуры чертежа' }],
      ['3', { running: 0, queued: 2, label: 'В очереди: Конструкции (2)' }],
    ]);

    render(
      <DocumentSections
        projectId="p-1"
        documents={DOCS}
        revisionsOf={() => null}
        activityByDocument={activityByDocument}
      />,
    );

    const arButton = screen.getByRole('button', { name: /Архитектурные решения/ });
    expect(arButton).toHaveTextContent('1');
    expect(within(arButton).getByTestId('section-process-ar')).toHaveAttribute(
      'data-state',
      'running',
    );

    const ios2Button = screen.getByRole('button', {
      name: /Водоснабжение и пожаротушение \(ИОС2\)/,
    });
    expect(ios2Button).toHaveTextContent('2');
    expect(within(ios2Button).getByTestId('section-process-ios2')).toHaveAttribute(
      'data-state',
      'queued',
    );

    const arRegion = screen.getByRole('region', { name: 'Архитектурные решения' });
    expect(within(arRegion).getByTestId('document-process-indicator')).toHaveAttribute(
      'data-state',
      'running',
    );
    expect(within(arRegion).getByTestId('document-process-bar')).toBeInTheDocument();
  });

  it('выводит цветной итог 1/1 и 1/2 в заголовках секций, когда по ним проведена работа', () => {
    const summaryByDocument = new Map([
      [
        '1',
        {
          document_id: '1',
          sheets_total: 4,
          sheets_done: 4,
          sheets_review: 0,
          sheets_running: 0,
          sheets_failed: 0,
          sheets_idle: 0,
        },
      ],
      [
        '3',
        {
          document_id: '3',
          sheets_total: 5,
          sheets_done: 5,
          sheets_review: 0,
          sheets_running: 0,
          sheets_failed: 0,
          sheets_idle: 0,
        },
      ],
      [
        '4',
        {
          document_id: '4',
          sheets_total: 3,
          sheets_done: 0,
          sheets_review: 0,
          sheets_running: 0,
          sheets_failed: 0,
          sheets_idle: 3,
        },
      ],
    ]);

    render(
      <DocumentSections
        projectId="p-1"
        documents={DOCS}
        revisionsOf={() => null}
        summaryByDocument={summaryByDocument}
      />,
    );

    const arProgress = screen.getByTestId('section-progress-ar');
    expect(arProgress).toHaveTextContent('1/1');
    expect(arProgress).toHaveAttribute('data-tone', 'success');

    const ios2Progress = screen.getByTestId('section-progress-ios2');
    expect(ios2Progress).toHaveTextContent('1/2');
    expect(ios2Progress).toHaveAttribute('data-tone', 'warning');

    // Нетронутая секция «Прочее» остаётся с обычным числом без прогресс-плашки.
    expect(screen.queryByTestId('section-progress-other')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Прочее/ })).toHaveTextContent('1');
  });
});
