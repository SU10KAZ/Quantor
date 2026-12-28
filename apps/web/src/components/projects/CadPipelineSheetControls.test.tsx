import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { pipelineSheet, pipelineView, stage } from '@/components/workspace/cad/pipeline-fixtures';

import { CadPipelineSheetControls } from './CadPipelineSheetControls';

const mount = (state: 'review' | 'done') =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <CadPipelineSheetControls
        projectId="p1"
        revisionId="r1"
        position={1}
        sheet={pipelineSheet({
          state,
          views: [
            pipelineView({
              walls: stage({
                job_id: 'w1',
                job_type: 'cad_walls',
                quality_status: 'review',
                quality_reasons: ['высота этажа не определена'],
              }),
            }),
          ],
        })}
      />
    </QueryClientProvider>,
  );

describe('CadPipelineSheetControls: слово у замечаний порога качества', () => {
  it('лист на проверке - «на проверку»', () => {
    mount('review');
    expect(screen.getByText('на проверку')).toBeInTheDocument();
    expect(screen.queryByText('с замечаниями')).not.toBeInTheDocument();
  });

  it('готовый лист - «с замечаниями», причина видна', () => {
    mount('done');
    expect(screen.getByText('с замечаниями')).toBeInTheDocument();
    expect(screen.queryByText('на проверку')).not.toBeInTheDocument();
    expect(screen.getByText(/высота этажа не определена/)).toBeInTheDocument();
  });
});

it('повтор преобразования: сказано, что приёмку вида придётся сделать заново', () => {
  mount('done');
  fireEvent.click(screen.getByRole('button', { name: 'Посчитать заново' }));
  expect(screen.getByRole('dialog')).toHaveTextContent(
    'Приёмку вида и трассы нужно будет сделать заново',
  );
});
