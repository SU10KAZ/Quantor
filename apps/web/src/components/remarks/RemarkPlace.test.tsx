import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { RenderBackend, RenderRequest } from '@/lib/viewer/backend';

import { RemarkPlace } from './RemarkPlace';

const state = vi.hoisted(() => ({
  backend: null as RenderBackend | null,
  errorCode: null as string | null,
}));

vi.mock('@/components/viewer/useDocumentBackend', () => ({
  useDocumentBackend: () => ({ backend: state.backend, errorCode: state.errorCode }),
}));

vi.mock('@/lib/queries', () => ({
  useContentUrl: () => ({ data: { url: 'http://files/a.pdf' }, isError: false }),
}));

const requests: RenderRequest[] = [];

const backendWith = (render: (request: RenderRequest) => Promise<void>): RenderBackend => ({
  name: 'fake',
  pageCount: 10,
  geometry: () => Promise.resolve({ width: 2000, height: 1000, rotation: 90 }),
  render: (request) => {
    requests.push(request);
    return render(request);
  },
  destroy: () => undefined,
});

const place = (pageIndex = 4) => (
  <RemarkPlace
    revisionId="r1"
    pageIndex={pageIndex}
    bbox={[900, 450, 1100, 550]}
    state="open"
    label="АР1.1, Лист 5"
  />
);

beforeEach(() => {
  requests.length = 0;
  state.errorCode = null;
  state.backend = backendWith(() => Promise.resolve());
});

describe('фрагмент листа у замечания', () => {
  it('одна отрисовка части листа вокруг участка, рамка в тех же pt', async () => {
    render(place());
    const picture = await screen.findByRole('img', { name: 'Место замечания: АР1.1, Лист 5' });
    expect(requests).toHaveLength(1);
    expect(requests[0]).toMatchObject({
      pageIndex: 4,
      region: { x: 700, y: 275, width: 600, height: 450 },
    });
    expect(picture).toHaveAttribute('viewBox', '700 275 600 450');
    const frame = picture.querySelector('rect');
    expect(frame).toHaveAttribute('x', '900');
    expect(frame).toHaveAttribute('width', '200');
  });

  it('смена листа и размонтирование отменяют прежнюю отрисовку', async () => {
    state.backend = backendWith(() => new Promise(() => undefined));
    const view = render(place());
    await waitFor(() => expect(requests).toHaveLength(1));
    view.rerender(place(5));
    expect(requests[0]?.signal.aborted).toBe(true);
    await waitFor(() => expect(requests).toHaveLength(2));
    view.unmount();
    expect(requests[1]?.signal.aborted).toBe(true);
    expect(requests[1]?.canvas.width).toBe(0);
  });

  it('отказ отрисовки и открытия - сообщение, а не пустая рамка', async () => {
    state.backend = backendWith(() => Promise.reject(new Error('повреждён')));
    const view = render(place());
    expect(await screen.findByText(/не открылся/)).toBeInTheDocument();
    expect(screen.queryByRole('img')).toBeNull();
    view.unmount();

    state.backend = null;
    state.errorCode = 'PDF_LOAD_FAILED';
    render(place());
    expect(screen.getByText(/не открылся/)).toBeInTheDocument();
  });
});
