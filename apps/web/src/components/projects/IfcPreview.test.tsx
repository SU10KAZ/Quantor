import { downloadCadModelIfc, downloadCadMaskIfc } from '@quantor/api-client';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

import { IfcPreview } from './IfcPreview';

vi.mock('@quantor/api-client', async (original) => ({
  ...(await original<object>()),
  downloadCadModelIfc: vi.fn(),
  downloadCadMaskIfc: vi.fn(),
}));

it('просмотр локального файла не запрашивает серверный IFC', async () => {
  render(<IfcPreview />);
  expect(screen.queryByTitle('Модель IFC')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Открыть IFC' }));
  expect(await screen.findByTitle('Модель IFC')).toHaveAttribute('src', '/ifc.html');
  expect(downloadCadModelIfc).not.toHaveBeenCalled();
});

it('передаёт полученный IFC только окну просмотра на этом домене', async () => {
  const blob = new Blob(['IFC']);
  vi.mocked(downloadCadModelIfc).mockResolvedValueOnce({
    data: blob,
    request: new Request('https://localhost/'),
    response: new Response(),
  } as Awaited<ReturnType<typeof downloadCadModelIfc>>);
  render(<IfcPreview model={{ projectId: 'test', jobId: 'job' }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Посмотреть IFC' }));
  const frame = await screen.findByTitle<HTMLIFrameElement>('Модель IFC');
  expect(downloadCadModelIfc).toHaveBeenCalledWith(
    expect.objectContaining({ path: { project_id: 'test', job_id: 'job' }, parseAs: 'blob' }),
  );
  const spy = vi.spyOn(frame.contentWindow!, 'postMessage');
  fireEvent.load(frame);
  await waitFor(() =>
    expect(spy).toHaveBeenCalledWith({ type: 'quantor:model', blob }, window.location.origin),
  );
});

it('для предварительной модели сохраняет предупреждение и использует выгрузку масок', async () => {
  vi.mocked(downloadCadMaskIfc).mockResolvedValueOnce({
    data: new Blob(['IFC']),
    request: new Request('https://localhost/'),
    response: new Response(),
  } as Awaited<ReturnType<typeof downloadCadMaskIfc>>);
  render(<IfcPreview model={{ projectId: 'test', jobId: 'draft', preliminary: true }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Посмотреть IFC' }));
  expect(await screen.findByTitle('Модель IFC')).toBeVisible();
  expect(screen.getByText('IFC · Предварительно, не принято')).toBeVisible();
  expect(downloadCadMaskIfc).toHaveBeenCalledWith(
    expect.objectContaining({ path: { project_id: 'test', job_id: 'draft' }, parseAs: 'blob' }),
  );
});
