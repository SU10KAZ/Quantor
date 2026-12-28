import { downloadCadModelIfc, downloadCadMaskIfc } from '@quantor/api-client';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { IfcPreview } from './IfcPreview';

vi.mock('@quantor/api-client', async (original) => ({
  ...(await original<object>()),
  downloadCadModelIfc: vi.fn(),
  downloadCadMaskIfc: vi.fn(),
}));

const viewer = '<title>Quantor IFC</title>';
const model = { projectId: 'test', jobId: 'job' };

type ModelAnswer = Awaited<ReturnType<typeof downloadCadModelIfc>>;

const page = () => new Response(viewer, { headers: { 'content-type': 'text/html' } });
const answer = (data: Blob) =>
  ({
    data,
    request: new Request('https://localhost/'),
    response: new Response(),
  }) as ModelAnswer;

const deferred = <T,>() => {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
};

/** Запросы одного открытия: отвечают по команде теста и отмену намеренно не слушают. */
const holdRequests = () => {
  const html = deferred<Response>();
  const file = deferred<ModelAnswer>();
  const signals: { html?: AbortSignal | null; file?: AbortSignal | null } = {};
  vi.mocked(fetch).mockImplementationOnce((_url, init) => {
    signals.html = init?.signal;
    return html.promise;
  });
  vi.mocked(downloadCadModelIfc).mockImplementationOnce((options) => {
    signals.file = options.signal;
    return file.promise as ReturnType<typeof downloadCadModelIfc>;
  });
  return { html, file, signals };
};

/** Даёт обработчикам поздних ответов отработать, чтобы проверить отсутствие последствий. */
const settle = () =>
  act(async () => {
    await new Promise((done) => setTimeout(done, 20));
  });

const openPreview = () => fireEvent.click(screen.getByRole('button', { name: 'Посмотреть IFC' }));
const closePreview = () =>
  fireEvent.click(screen.getByRole('button', { name: 'Закрыть просмотр' }));

beforeEach(() => {
  vi.mocked(downloadCadModelIfc).mockReset();
  vi.mocked(downloadCadMaskIfc).mockReset();
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(viewer, { headers: { 'content-type': 'text/html' } })),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
});

it('не встраивает страницу ошибки вместо просмотрщика', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response('error', { status: 503 })),
  );
  render(<IfcPreview />);
  fireEvent.click(screen.getByRole('button', { name: 'Открыть IFC' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось загрузить просмотрщик');
  expect(screen.queryByTitle('Модель IFC')).toBeNull();
});

it('просмотр локального файла не запрашивает серверный IFC', async () => {
  render(<IfcPreview />);
  expect(screen.queryByTitle('Модель IFC')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Открыть IFC' }));
  expect(await screen.findByTitle('Модель IFC')).toHaveAttribute('srcdoc', viewer);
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

it('запрашивает просмотрщик и IFC одновременно, показывает модель после обоих ответов', async () => {
  const { html, file } = holdRequests();
  render(<IfcPreview model={model} />);
  openPreview();

  // Ни один запрос ещё не ответил, а отправлены уже оба.
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch).toHaveBeenCalledWith(
    '/ifc.html',
    expect.objectContaining({ mode: 'same-origin', redirect: 'error' }),
  );
  expect(downloadCadModelIfc).toHaveBeenCalledTimes(1);

  file.resolve(answer(new Blob(['IFC'])));
  await settle();
  expect(screen.getByRole('status')).toHaveTextContent('Открываем IFC…');
  expect(screen.queryByTitle('Модель IFC')).toBeNull();

  html.resolve(page());
  expect(await screen.findByTitle('Модель IFC')).toHaveAttribute('srcdoc', viewer);
  expect(screen.queryByRole('status')).toBeNull();
});

it('закрытие отменяет оба запроса, поздние ответы ничего не показывают', async () => {
  const { html, file, signals } = holdRequests();
  render(<IfcPreview model={model} />);
  openPreview();
  expect(signals.html?.aborted).toBe(false);
  expect(signals.file?.aborted).toBe(false);

  closePreview();
  expect(signals.html?.aborted).toBe(true);
  expect(signals.file?.aborted).toBe(true);

  html.resolve(page());
  file.reject(new Error('поздний отказ'));
  await settle();
  expect(screen.queryByTitle('Модель IFC')).toBeNull();
  expect(screen.queryByRole('alert')).toBeNull();
});

it('уход со страницы отменяет оба запроса', () => {
  const { signals } = holdRequests();
  const { unmount } = render(<IfcPreview model={model} />);
  openPreview();
  unmount();
  expect(signals.html?.aborted).toBe(true);
  expect(signals.file?.aborted).toBe(true);
});

it('после повторного открытия ответы прежнего не подменяют новую модель', async () => {
  const first = holdRequests();
  const second = holdRequests();
  render(<IfcPreview model={model} />);
  openPreview();
  closePreview();
  openPreview();
  expect(first.signals.html?.aborted).toBe(true);
  expect(second.signals.html?.aborted).toBe(false);
  expect(second.signals.file?.aborted).toBe(false);

  first.html.resolve(page());
  first.file.resolve(answer(new Blob(['старый'])));
  await settle();
  expect(screen.getByRole('status')).toBeInTheDocument();
  expect(screen.queryByTitle('Модель IFC')).toBeNull();

  const fresh = new Blob(['новый']);
  second.html.resolve(page());
  second.file.resolve(answer(fresh));
  const frame = await screen.findByTitle<HTMLIFrameElement>('Модель IFC');
  const spy = vi.spyOn(frame.contentWindow!, 'postMessage');
  fireEvent.load(frame);
  // toHaveBeenCalledWith не отличает один Blob от другого: сверяем сам объект.
  const messages = spy.mock.calls.map(([data]) => data as { type: string; blob: Blob });
  expect(messages.length).toBeGreaterThan(0);
  expect(messages.every(({ blob }) => blob === fresh)).toBe(true);
});

it('отказ IFC виден сразу, отменяет просмотрщик и не мешает открыть заново', async () => {
  const { html, file, signals } = holdRequests();
  render(<IfcPreview model={model} />);
  openPreview();

  file.reject({ detail: { code: 'CAD_RESULT_NOT_READY' } });
  expect(await screen.findByRole('alert')).toHaveTextContent('Результат расчёта ещё не готов.');
  expect(signals.html?.aborted).toBe(true);

  html.resolve(page());
  await settle();
  expect(screen.queryByTitle('Модель IFC')).toBeNull();
  expect(screen.getByRole('alert')).toBeInTheDocument();

  closePreview();
  const retry = holdRequests();
  openPreview();
  expect(screen.queryByRole('alert')).toBeNull();
  retry.html.resolve(page());
  retry.file.resolve(answer(new Blob(['IFC'])));
  expect(await screen.findByTitle('Модель IFC')).toBeInTheDocument();
});

it('отказ просмотрщика отменяет загрузку IFC, её отказ не заменяет причину', async () => {
  const { html, file, signals } = holdRequests();
  render(<IfcPreview model={model} />);
  openPreview();

  html.resolve(new Response('error', { status: 503 }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось загрузить просмотрщик');
  expect(signals.file?.aborted).toBe(true);

  file.reject(new DOMException('Отменено', 'AbortError'));
  await settle();
  expect(screen.getByRole('alert')).toHaveTextContent('Не удалось загрузить просмотрщик');
  expect(screen.queryByTitle('Модель IFC')).toBeNull();
});
