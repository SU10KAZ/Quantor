import type { CadDecisionRead } from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { IWorkspaceCadMep } from '@/components/workspace/cad/types';
import { CANDIDATE_SCHEMA } from '@/lib/cad/mep-candidate';

const api = vi.hoisted(() => ({
  approveCadView: vi.fn(),
  createCadMepRoutes: vi.fn(),
  createCadEomRoutes: vi.fn(),
  readCadEomJob: vi.fn(),
  readCadEomRoutes3D: vi.fn(),
  acceptCadMepRoutes: vi.fn(),
  downloadCadArtifact: vi.fn(),
  revokeCadDecision: vi.fn(),
  recomputeCadMepRoutes: vi.fn(),
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...api,
}));

import { CadMepPanel } from './CadMepPanel';

const PARENT = {
  projectId: 'p1',
  revisionId: 'r1',
  jobId: 'job-parent',
  attempt: 2,
  pageIndex: 80,
  view: 1,
};
const ROUTE_PARAMS = { ...PARENT, jobId: 'job-route', attempt: 1 };

const decision = (kind: 'view_approval' | 'mep_acceptance'): CadDecisionRead => ({
  id: 'd1',
  kind,
  job_id: 'job',
  attempt: 1,
  page_index: 80,
  view: 1,
  artifact_sha256: 'x'.repeat(64),
  decided_by: 'u1',
  decided_by_name: 'Инженер Иванов',
  decided_at: '2026-11-10T10:00:00Z',
  comment: null,
  revoked_at: null,
  revoked_by: null,
  revoked_by_name: null,
  revoke_reason: null,
});

const candidate = {
  schema: CANDIDATE_SCHEMA,
  status: 'candidate_requires_review',
  elevation: {
    floor_elevation_mm: { value: 10000, source: 'operator' },
    floor_height_mm: { value: 3000, source: 'operator' },
    sheet_marks_mm: [],
  },
  assumptions: [{ name: 'z_heat_mm', value: 50, unit: 'мм', note: 'подводка' }],
  apartments: [
    { idx: 1, number: 'Кв 1', lengths_own_lines: { heating: { plan_m: 4, len3d_m: 5 } } },
  ],
  routes: {
    by_layer: { 'M-OV-T1': { plan_m: 2, len3d_m: 2.5, polylines: 1 } },
    by_system: { heating: { plan_m: 4, len3d_m: 5 } },
    totals: { plan_m: 4, len3d_m: 5 },
  },
  issues: [{ code: 'elevation_mismatch', message: 'отметка не найдена', apartment: null }],
  notes: [],
};

const mep = (patch: Partial<IWorkspaceCadMep> = {}): IWorkspaceCadMep => ({
  parent: PARENT,
  approval: null,
  revokedDecisions: [],
  routeJobs: [],
  route: null,
  openRemarks: 0,
  onSelectRoute: vi.fn(),
  ...patch,
});

const mount = (value: ComponentProps<typeof CadMepPanel>) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <CadMepPanel {...value} />
    </QueryClientProvider>,
  );
};

const routeState = (patch: Partial<NonNullable<IWorkspaceCadMep['route']>> = {}) => ({
  summaryId: 'job-route',
  job: {
    status: 'succeeded',
    attempt: 1,
    stage: null,
    error_code: null,
    error_message: null,
    floor_elevation_mm: 10000,
    floor_height_mm: 3000,
    generator_version: 'cad_mep.v2',
    floor_elevation_source: 'operator',
    floor_height_source: 'operator',
    approval_revoked: false,
    result_attempt: 1,
    route_attempts: [],
  } as unknown as NonNullable<IWorkspaceCadMep['route']>['job'],
  params: ROUTE_PARAMS,
  acceptance: null,
  revokedDecisions: [],
  error: null,
  ...patch,
});

const failure = (code: string) => ({ detail: { code } });

const buildButton = () => screen.getByRole('button', { name: 'Построить трассы, ЭОМ и СС' });
/** Отправка открывается, когда прочитано последнее задание листа. */
const submitBuild = async () => {
  await waitFor(() => expect(buildButton()).toBeEnabled());
  fireEvent.click(buildButton());
};

beforeEach(() => {
  vi.clearAllMocks();
  api.downloadCadArtifact.mockResolvedValue({ data: candidate });
  api.createCadEomRoutes.mockResolvedValue({
    data: { job_id: 'job-eom', status: 'queued', attempt: 0 },
  });
  api.readCadEomJob.mockRejectedValue(failure('CAD_EOM_NOT_FOUND'));
});

describe('вкладка «Трассы»: одобрение вида', () => {
  it('открытых замечаний нет - вид можно одобрить', async () => {
    api.approveCadView.mockResolvedValue({ data: decision('view_approval') });
    mount(mep());
    const button = screen.getByRole('button', { name: 'Принять вид' });
    expect(button).toBeEnabled();
    fireEvent.click(button);
    await waitFor(() => expect(api.approveCadView).toHaveBeenCalledTimes(1));
    expect(api.approveCadView.mock.calls[0]?.[0]).toMatchObject({
      path: { job_id: 'job-parent', page_index: 80, view: 1 },
      body: { attempt: 2 },
    });
  });

  it('открытые замечания блокируют кнопку и называют причину', () => {
    mount(mep({ openRemarks: 3 }));
    expect(screen.getByRole('button', { name: 'Принять вид' })).toBeDisabled();
    expect(screen.getByText(/открытые замечания \(3\)/)).toBeInTheDocument();
  });

  it('замечания ещё не прочитаны - кнопка заблокирована', () => {
    mount(mep({ openRemarks: null }));
    expect(screen.getByRole('button', { name: 'Принять вид' })).toBeDisabled();
  });

  it('отказ 409 показывается русским текстом', async () => {
    api.approveCadView.mockRejectedValue(failure('CAD_OPEN_REMARKS'));
    mount(mep());
    fireEvent.click(screen.getByRole('button', { name: 'Принять вид' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Есть открытые замечания: закройте их или отметьте проверенными.',
    );
  });

  it('одобренный вид показывает, кто и когда, и кнопки одобрения нет', () => {
    mount(mep({ approval: decision('view_approval') }));
    expect(screen.queryByRole('button', { name: 'Принять вид' })).toBeNull();
    expect(screen.getByTestId('mep-decision')).toHaveTextContent('Вид принят');
    expect(screen.getByTestId('mep-decision')).toHaveTextContent('Инженер Иванов');
    expect(screen.queryByTestId('mep-decision-carried')).toBeNull();
  });

  it('перенесённое решение помечено', () => {
    mount(mep({ approval: { ...decision('view_approval'), carried_from_id: 'd0' } }));
    expect(screen.getByTestId('mep-decision-carried')).toHaveTextContent('геометрия не изменилась');
  });

  it('у перенесённого решения показана дата исходного', () => {
    mount(
      mep({
        approval: {
          ...decision('view_approval'),
          carried_from_id: 'd0',
          carried_from_decided_at: '2026-11-20T09:30:00Z',
        },
      }),
    );
    const text = screen.getByTestId('mep-decision-carried').textContent ?? '';
    expect(text).toContain('Перенесено с расчёта от ');
    expect(text).toContain('(геометрия не изменилась)');
  });
});

describe('вкладка «Трассы»: построение', () => {
  it('без одобрения формы нет, есть подсказка', () => {
    mount(mep());
    expect(screen.queryByRole('form', { name: 'Построить трассы, ЭОМ и СС' })).toBeNull();
    expect(screen.getByText('Трассы строятся только по принятому виду.')).toBeInTheDocument();
  });

  it('по умолчанию полей нет: отметка и высота определяются по документации', async () => {
    api.createCadMepRoutes.mockResolvedValue({
      data: { job_id: 'job-route', status: 'queued', attempt: 0 },
    });
    const value = mep({ approval: decision('view_approval') });
    mount(value);
    expect(
      screen.getByText('Отметка и высота этажа будут определены по документации.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'Отметка пола, мм' })).toBeNull();
    await submitBuild();
    await waitFor(() => expect(value.onSelectRoute).toHaveBeenCalledWith('job-route'));
    expect(api.createCadMepRoutes.mock.calls[0]?.[0]).toMatchObject({
      body: { attempt: 2, floor_elevation_mm: null, floor_height_mm: null },
    });
  });

  it('одна кнопка ставит и трассы, и ЭОМ и СС: тот же вид, те же отметка и высота', async () => {
    api.createCadMepRoutes.mockResolvedValue({
      data: { job_id: 'job-route', status: 'queued', attempt: 0 },
    });
    const value = mep({ approval: decision('view_approval') });
    mount(value);
    fireEvent.click(screen.getByRole('button', { name: 'Задать вручную' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Отметка пола, мм' }), {
      target: { value: '47600' },
    });
    fireEvent.change(screen.getByRole('textbox', { name: 'Высота этажа, мм' }), {
      target: { value: '3300' },
    });
    await submitBuild();
    await waitFor(() => expect(api.createCadEomRoutes).toHaveBeenCalledTimes(1));
    expect(api.createCadMepRoutes).toHaveBeenCalledTimes(1);
    expect(api.createCadEomRoutes.mock.calls[0]?.[0]).toMatchObject({
      path: { job_id: 'job-parent', page_index: 80, view: 1 },
      body: { attempt: 2, floor_elevation_mm: 47600, floor_height_mm: 3300 },
    });
  });

  it('трассы не поставлены - ЭОМ и СС не ставятся', async () => {
    api.createCadMepRoutes.mockRejectedValue(failure('CAD_VIEW_NOT_APPROVED'));
    mount(mep({ approval: decision('view_approval') }));
    await submitBuild();
    expect(await screen.findByText('Вид не принят: сначала примите его.')).toBeInTheDocument();
    expect(api.createCadEomRoutes).not.toHaveBeenCalled();
  });

  it('отказ ЭОМ и СС показан отдельно, трассы при этом открыты', async () => {
    api.createCadMepRoutes.mockResolvedValue({
      data: { job_id: 'job-route', status: 'queued', attempt: 0 },
    });
    api.createCadEomRoutes.mockRejectedValue(failure('CAD_VIEW_NOT_APPROVED'));
    const value = mep({ approval: decision('view_approval') });
    mount(value);
    await submitBuild();
    await waitFor(() => expect(value.onSelectRoute).toHaveBeenCalledWith('job-route'));
    expect(await screen.findByText(/^ЭОМ и СС не поставлены: Вид не принят/)).toBeInTheDocument();
  });

  it('новое задание - без сообщения о прежнем', async () => {
    api.createCadMepRoutes.mockResolvedValue({
      data: { job_id: 'job-route', status: 'queued', attempt: 0 },
    });
    const value = mep({ approval: decision('view_approval') });
    mount(value);
    await submitBuild();
    await waitFor(() => expect(value.onSelectRoute).toHaveBeenCalledWith('job-route'));
    expect(screen.queryByText(/с этими параметрами/)).toBeNull();
  });

  it('прежнее готовое задание: открыто и сказано, что трассы уже построены', async () => {
    api.createCadMepRoutes.mockResolvedValue({
      data: { job_id: 'job-route', status: 'succeeded', attempt: 1 },
    });
    const value = mep({ approval: decision('view_approval') });
    mount(value);
    await submitBuild();
    await waitFor(() => expect(value.onSelectRoute).toHaveBeenCalledWith('job-route'));
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Трассы с этими параметрами уже построены — открыт готовый результат.',
    );
  });

  it('предупреждение постановки о неоднозначной высоте по разрезам показывается текстом', async () => {
    api.createCadMepRoutes.mockResolvedValue({
      data: { job_id: 'job-route', warnings: ['section_level_ambiguous'] },
    });
    const value = mep({ approval: decision('view_approval') });
    mount(value);
    await submitBuild();
    expect(
      await screen.findByText(
        /несколько принятых уровней с разной высотой — уточните уровни на листе разреза/,
      ),
    ).toBeInTheDocument();
  });

  it('неверный ручной ввод не уходит на сервер', async () => {
    mount(mep({ approval: decision('view_approval') }));
    fireEvent.click(screen.getByRole('button', { name: 'Задать вручную' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Высота этажа, мм' }), {
      target: { value: '1500' },
    });
    await submitBuild();
    expect(api.createCadMepRoutes).not.toHaveBeenCalled();
    expect(screen.getByText(/Высота этажа вне пределов/)).toBeInTheDocument();
  });

  it('число и ширина щитов уходят только в ЭОМ и СС', async () => {
    api.createCadMepRoutes.mockResolvedValue({
      data: { job_id: 'job-route', status: 'queued', attempt: 0 },
    });
    mount(mep({ approval: decision('view_approval') }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Щитов на этаже' }), {
      target: { value: '2' },
    });
    fireEvent.change(screen.getByRole('textbox', { name: 'Ширина щита, мм' }), {
      target: { value: '800' },
    });
    await submitBuild();
    await waitFor(() => expect(api.createCadEomRoutes).toHaveBeenCalledTimes(1));
    expect(api.createCadEomRoutes.mock.calls[0]?.[0]).toMatchObject({
      body: { floor_panels: 2, floor_panel_width_mm: 800 },
    });
    const sent = api.createCadMepRoutes.mock.calls[0]?.[0] as { body: object };
    expect(sent.body).not.toHaveProperty('floor_panels');
    expect(sent.body).not.toHaveProperty('floor_panel_width_mm');
  });

  it('пустые поля щитов уходят как null', async () => {
    api.createCadMepRoutes.mockResolvedValue({
      data: { job_id: 'job-route', status: 'queued', attempt: 0 },
    });
    mount(mep({ approval: decision('view_approval') }));
    await submitBuild();
    await waitFor(() => expect(api.createCadEomRoutes).toHaveBeenCalledTimes(1));
    expect(api.createCadEomRoutes.mock.calls[0]?.[0]).toMatchObject({
      body: { floor_panels: null, floor_panel_width_mm: null },
    });
  });

  const lastEomJob = (patch: Record<string, unknown> = {}) => ({
    data: { job_id: 'job-eom', status: 'failed', finished_at: null, ...patch },
  });
  const panelsField = () => screen.getByRole('textbox', { name: 'Щитов на этаже' });
  const widthField = () => screen.getByRole('textbox', { name: 'Ширина щита, мм' });
  const routesCreated = () =>
    api.createCadMepRoutes.mockResolvedValue({
      data: { job_id: 'job-route', status: 'queued', attempt: 0 },
    });

  it('поля щитов открываются со значениями последнего задания, они и уходят', async () => {
    routesCreated();
    api.readCadEomJob.mockResolvedValue(lastEomJob({ floor_panels: 3, floor_panel_width_mm: 900 }));
    mount(mep({ approval: decision('view_approval') }));
    await waitFor(() => expect(panelsField()).toHaveValue('3'));
    expect(widthField()).toHaveValue('900');
    await submitBuild();
    await waitFor(() => expect(api.createCadEomRoutes).toHaveBeenCalledTimes(1));
    expect(api.createCadEomRoutes.mock.calls[0]?.[0]).toMatchObject({
      body: { floor_panels: 3, floor_panel_width_mm: 900 },
    });
  });

  it('очищенное поле щитов уходит как null', async () => {
    routesCreated();
    api.readCadEomJob.mockResolvedValue(lastEomJob({ floor_panels: 3, floor_panel_width_mm: 900 }));
    mount(mep({ approval: decision('view_approval') }));
    await waitFor(() => expect(panelsField()).toHaveValue('3'));
    fireEvent.click(screen.getByRole('button', { name: 'Очистить: Щитов на этаже' }));
    expect(panelsField()).toHaveValue('');
    await submitBuild();
    await waitFor(() => expect(api.createCadEomRoutes).toHaveBeenCalledTimes(1));
    expect(api.createCadEomRoutes.mock.calls[0]?.[0]).toMatchObject({
      body: { floor_panels: null, floor_panel_width_mm: 900 },
    });
  });

  it('в последнем задании щиты не заданы - поля пустые, строки об ошибке нет', async () => {
    api.readCadEomJob.mockResolvedValue(
      lastEomJob({ floor_panels: null, floor_panel_width_mm: null }),
    );
    mount(mep({ approval: decision('view_approval') }));
    await waitFor(() => expect(buildButton()).toBeEnabled());
    expect(panelsField()).toHaveValue('');
    expect(widthField()).toHaveValue('');
    expect(screen.queryByText(/Прошлые значения щитов не прочитаны/)).toBeNull();
  });

  it('пока последнее задание читается, отправки нет', () => {
    api.readCadEomJob.mockReturnValue(new Promise(() => undefined));
    mount(mep({ approval: decision('view_approval') }));
    expect(buildButton()).toBeDisabled();
    fireEvent.click(buildButton());
    expect(api.createCadMepRoutes).not.toHaveBeenCalled();
  });

  it('последнее задание не прочиталось - строка с предупреждением, отправка открыта', async () => {
    api.readCadEomJob.mockRejectedValue(failure('INTERNAL_ERROR'));
    mount(mep({ approval: decision('view_approval') }));
    expect(
      await screen.findByText('Прошлые значения щитов не прочитаны: проверьте поля.'),
    ).toHaveAttribute('role', 'note');
    expect(panelsField()).toHaveValue('');
    expect(buildButton()).toBeEnabled();
  });

  it('лист сменён до ответа механики - ЭОМ и СС всё равно ставятся на прежний лист', async () => {
    let answer: (value: unknown) => void = () => undefined;
    api.createCadMepRoutes.mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const onSelectRoute = vi.fn();
    const view = (pageIndex: number) => (
      <QueryClientProvider client={client}>
        <CadMepPanel
          {...mep({
            parent: { ...PARENT, pageIndex },
            approval: decision('view_approval'),
            onSelectRoute,
          })}
        />
      </QueryClientProvider>
    );
    const { rerender } = render(view(80));
    fireEvent.change(panelsField(), { target: { value: '3' } });
    fireEvent.change(widthField(), { target: { value: '900' } });
    await submitBuild();
    await waitFor(() => expect(api.createCadMepRoutes).toHaveBeenCalledTimes(1));
    rerender(view(81));
    expect(api.createCadEomRoutes).not.toHaveBeenCalled();
    answer({ data: { job_id: 'job-route', status: 'queued', attempt: 0 } });
    await waitFor(() => expect(api.createCadEomRoutes).toHaveBeenCalledTimes(1));
    expect(api.createCadEomRoutes.mock.calls[0]?.[0]).toMatchObject({
      path: { project_id: 'p1', revision_id: 'r1', job_id: 'job-parent', page_index: 80, view: 1 },
      body: { attempt: 2, floor_panels: 3, floor_panel_width_mm: 900 },
    });
    // Трассы прежнего листа на новом не открываются.
    expect(onSelectRoute).not.toHaveBeenCalled();
  });

  it('на другом листе введённые щиты не остаются', () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = (pageIndex: number) => (
      <QueryClientProvider client={client}>
        <CadMepPanel
          {...mep({ parent: { ...PARENT, pageIndex }, approval: decision('view_approval') })}
        />
      </QueryClientProvider>
    );
    const { rerender } = render(view(80));
    fireEvent.change(panelsField(), { target: { value: '5' } });
    rerender(view(81));
    expect(panelsField()).toHaveValue('');
  });

  it.each([
    ['Щитов на этаже', '13', /Число щитов вне пределов/],
    ['Ширина щита, мм', '200', /Ширина щита вне пределов/],
  ])('неверное поле «%s» не уходит на сервер', async (name, value, message) => {
    mount(mep({ approval: decision('view_approval') }));
    fireEvent.change(screen.getByRole('textbox', { name }), { target: { value } });
    await submitBuild();
    expect(screen.getByRole('alert')).toHaveTextContent(message);
    expect(api.createCadMepRoutes).not.toHaveBeenCalled();
    expect(api.createCadEomRoutes).not.toHaveBeenCalled();
  });

  it('у полей есть крестик очистки', () => {
    mount(mep({ approval: decision('view_approval') }));
    fireEvent.click(screen.getByRole('button', { name: 'Задать вручную' }));
    const field = screen.getByRole('textbox', { name: 'Отметка пола, мм' });
    fireEvent.change(field, { target: { value: '47600' } });
    fireEvent.click(screen.getByRole('button', { name: 'Очистить: Отметка пола, мм' }));
    expect(field).toHaveValue('');
  });

  it('вводы уходят целыми мм, созданное задание открывается', async () => {
    api.createCadMepRoutes.mockResolvedValue({
      data: { job_id: 'job-route', status: 'queued', attempt: 0 },
    });
    const value = mep({ approval: decision('view_approval') });
    mount(value);
    fireEvent.click(screen.getByRole('button', { name: 'Задать вручную' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Отметка пола, мм' }), {
      target: { value: '47600' },
    });
    fireEvent.change(screen.getByRole('textbox', { name: 'Высота этажа, мм' }), {
      target: { value: '3300' },
    });
    await submitBuild();
    await waitFor(() => expect(value.onSelectRoute).toHaveBeenCalledWith('job-route'));
    expect(api.createCadMepRoutes.mock.calls[0]?.[0]).toMatchObject({
      path: { job_id: 'job-parent', page_index: 80, view: 1 },
      body: { attempt: 2, floor_elevation_mm: 47600, floor_height_mm: 3300 },
    });
  });

  it('отказ «вид не одобрен» (409) показан текстом', async () => {
    api.createCadMepRoutes.mockRejectedValue(failure('CAD_VIEW_NOT_APPROVED'));
    mount(mep({ approval: decision('view_approval') }));
    fireEvent.click(screen.getByRole('button', { name: 'Задать вручную' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Отметка пола, мм' }), {
      target: { value: '1000' },
    });
    fireEvent.change(screen.getByRole('textbox', { name: 'Высота этажа, мм' }), {
      target: { value: '3000' },
    });
    await submitBuild();
    expect(await screen.findByText('Вид не принят: сначала примите его.')).toBeInTheDocument();
  });
});

describe('вкладка «Трассы»: выбранные трассы', () => {
  const withRoute = (patch: Partial<IWorkspaceCadMep> = {}, route = routeState()) =>
    mep({
      approval: decision('view_approval'),
      routeJobs: [
        {
          job_id: 'job-route',
          status: 'succeeded',
          attempt: 1,
          created_at: '2026-11-10T10:00:00Z',
          finished_at: null,
          error_code: null,
          floor_elevation_mm: 10000,
          floor_height_mm: 3000,
          generator_version: 'cad_mep.v2',
          accepted: false,
          approval_id: 'd1',
          approval_revoked: false,
        },
      ],
      route,
      ...patch,
    });

  it('список трасс открывает выбранное задание', () => {
    const value = mep({
      approval: decision('view_approval'),
      routeJobs: withRoute().routeJobs,
    });
    mount(value);
    fireEvent.click(screen.getByRole('button', { name: /пол 10000/ }));
    expect(value.onSelectRoute).toHaveBeenCalledWith('job-route');
  });

  it('источник высоты и предупреждение берутся из выбранного задания', async () => {
    const base = routeState();
    const job = {
      ...base.job,
      levels_source: 'section',
      clear_height_mm: 3000,
      warnings: ['section_level_ambiguous'],
    } as unknown as NonNullable<IWorkspaceCadMep['route']>['job'];
    mount(withRoute({}, routeState({ job })));
    expect(await screen.findByTestId('mep-route-levels')).toHaveTextContent(
      'Высота в свету: 3000 мм — по разрезам',
    );
    expect(screen.getByTestId('mep-route-warning')).toHaveTextContent(
      /уточните уровни на листе разреза/,
    );
  });

  it('ответ к документации и его предупреждение показываются в задании трасс', async () => {
    const base = routeState();
    const job = {
      ...base.job,
      levels_source: 'doc_answer',
      slab_thickness_mm: 220,
      levels_doc_answer: {
        answer_id: 'a1',
        question_code: 'slab_thickness',
        answer_source: 'document',
        file_name: 'КР.pdf',
        page_index: 2,
      },
      warnings: ['doc_answer_ambiguous'],
    } as unknown as NonNullable<IWorkspaceCadMep['route']>['job'];
    mount(withRoute({}, routeState({ job })));
    expect(await screen.findByTestId('mep-route-levels')).toHaveTextContent(
      'Плита 220 мм — по ответу к документации (КР.pdf, стр. 3)',
    );
    expect(screen.getByTestId('mep-route-warning')).toHaveTextContent(/ответы к документации/);
  });

  it('без источника высоты - допущение движка', async () => {
    mount(withRoute());
    expect(await screen.findByTestId('mep-route-levels')).toHaveTextContent(
      'Высота: допущение расчёта',
    );
    expect(screen.queryByTestId('mep-route-warning')).toBeNull();
  });

  it('показывает длины по системам и квартирам, проблемы и допущения', async () => {
    mount(withRoute());
    expect(await screen.findByTestId('mep-candidate')).toBeInTheDocument();
    expect(screen.getByText('Итого по системам')).toBeInTheDocument();
    // Одна колонка «Длина, м» - расчёт; «План» и «3D» - только виды, своих чисел у них нет.
    const totals = screen.getByRole('table', { name: 'Итого по системам' });
    expect(within(totals).getByRole('columnheader', { name: 'Длина, м' })).toBeInTheDocument();
    expect(within(totals).queryByRole('columnheader', { name: 'План, м' })).toBeNull();
    expect(within(totals).getByRole('row', { name: 'Всего 5,00' })).toBeInTheDocument();
    expect(screen.getByText('Квартира Кв 1')).toBeInTheDocument();
    expect(screen.getByText('elevation_mismatch')).toBeInTheDocument();
    expect(screen.getByText(/Допущения \(1\)/)).toBeInTheDocument();
    expect(api.downloadCadArtifact.mock.calls[0]?.[0]).toMatchObject({
      path: { job_id: 'job-route', name: 'views/p081_v01/candidate.json' },
    });
  });

  it('общая спецификация: механика и ЭОМ/СС одним списком, система раскрывается', async () => {
    api.downloadCadArtifact.mockResolvedValue({
      data: {
        ...candidate,
        routes: {
          ...candidate.routes,
          layers: { 'M-OV-T1': { system: 'heating' } },
          by_layer_dims: { 'M-OV-T1': { by_dn_mm: { '20': { plan_m: 1, len3d_m: 2 } } } },
        },
      },
    });
    api.readCadEomJob.mockResolvedValue({
      data: {
        job_id: 'job-eom',
        status: 'succeeded',
        stage: null,
        progress: 1,
        error_code: null,
        error_message: null,
        generator_version: 'cad_eom.v0.1',
        created_at: '2026-11-10T10:00:00Z',
        finished_at: '2026-11-10T10:01:00Z',
      },
    });
    api.readCadEomRoutes3D.mockResolvedValue({
      data: {
        job_id: 'job-eom',
        generator_version: 'cad_eom.v0.1',
        floor_elevation_mm: 10000,
        floor_height_mm: 3000,
        levels_elevation_mm: 10000,
        levels_height_mm: 3000,
        heights_match: true,
        polylines: [],
        elements: [],
        quantities: [
          { system: 'ЭОМ: питающие линии', item: 'ППГнг(А)-HF 5×6', unit: 'м', qty: 12.5 },
          { system: 'СС: оборудование', item: 'Шкаф СС', unit: 'шт', qty: 1 },
        ],
        apartments: 2,
        issues: [],
      },
    });
    mount(withRoute());
    // Отдельной кнопки ЭОМ и СС больше нет: строит одна кнопка раздела 2.
    expect(screen.queryByRole('button', { name: /^(Построить|Перестроить) ЭОМ и СС$/ })).toBeNull();
    const spec = await screen.findByTestId('mep-spec');
    await waitFor(() => expect(within(spec).getAllByTestId('spec-system')).toHaveLength(3));
    const [heating, feed, ss] = within(spec).getAllByTestId('spec-system') as [
      HTMLElement,
      HTMLElement,
      HTMLElement,
    ];
    expect(heating).toHaveTextContent('Отопление');
    expect(heating).toHaveTextContent('5,00 м');
    expect(feed).toHaveTextContent('ЭОМ: питающие линии');
    expect(feed).toHaveTextContent('1 поз.');
    expect(ss).toHaveTextContent('СС: оборудование');
    expect(within(spec).getByTestId('spec-eom-status')).toHaveTextContent(
      'ЭОМ и СС: построены · квартир: 2',
    );
    expect(within(spec).getByTestId('spec-eom-status')).toHaveAttribute(
      'title',
      'Версия расчёта cad_eom.v0.1',
    );
    fireEvent.click(within(heating).getByText('Отопление'));
    expect(heating).toHaveAttribute('open');
    const rows = within(heating).getByRole('table', { name: 'Спецификация: Отопление' });
    expect(
      within(rows).getByRole('row', { name: 'Отопление подача Т1, Ø20 мм 2,00 м' }),
    ).toBeInTheDocument();
    expect(
      within(rows).getByRole('row', { name: 'Отопление подача Т1, размер не определён 0,50 м' }),
    ).toBeInTheDocument();
    expect(within(feed).getByText('ППГнг(А)-HF 5×6')).toBeInTheDocument();
    expect(within(feed).getByText('12,5 м')).toBeInTheDocument();
  });

  it('файл не по схеме - понятная ошибка вместо итогов', async () => {
    api.downloadCadArtifact.mockResolvedValue({ data: { schema: 'другая' } });
    mount(withRoute());
    expect(await screen.findByText(/формат не совпал с ожидаемым/)).toBeInTheDocument();
  });

  it('принять можно без открытых замечаний; до принятия скачивания нет', () => {
    mount(withRoute({ openRemarks: 0 }));
    expect(screen.getByRole('button', { name: 'Принять трассы (этаж целиком)' })).toBeEnabled();
    expect(screen.queryByRole('link', { name: 'Скачать 3D DXF' })).toBeNull();
  });

  it('открытые замечания на трассах блокируют принятие', () => {
    mount(withRoute({ openRemarks: 2 }));
    expect(screen.getByRole('button', { name: 'Принять трассы (этаж целиком)' })).toBeDisabled();
    expect(screen.getByText(/открытые замечания \(2\)/)).toBeInTheDocument();
  });

  it('принятие отправляет попытку route-задания', async () => {
    api.acceptCadMepRoutes.mockResolvedValue({ data: decision('mep_acceptance') });
    mount(withRoute());
    fireEvent.click(screen.getByRole('button', { name: 'Принять трассы (этаж целиком)' }));
    await waitFor(() => expect(api.acceptCadMepRoutes).toHaveBeenCalledTimes(1));
    expect(api.acceptCadMepRoutes.mock.calls[0]?.[0]).toMatchObject({
      path: { job_id: 'job-route' },
      body: { attempt: 1 },
    });
  });

  it('отказ принятия (409) показан текстом', async () => {
    api.acceptCadMepRoutes.mockRejectedValue(failure('CAD_ALREADY_DECIDED'));
    mount(withRoute());
    fireEvent.click(screen.getByRole('button', { name: 'Принять трассы (этаж целиком)' }));
    expect(await screen.findByText('Решение по этому виду уже принято.')).toBeInTheDocument();
  });

  it('после принятия видно, кто принял, и есть ссылка «Скачать 3D DXF»', () => {
    mount(withRoute({}, routeState({ acceptance: decision('mep_acceptance') })));
    expect(screen.queryByRole('button', { name: 'Принять трассы (этаж целиком)' })).toBeNull();
    const link = screen.getByRole('link', { name: 'Скачать 3D DXF' });
    expect(link.getAttribute('href')).toContain(
      '/revisions/r1/cad/job-route/artifacts/views/p081_v01/mep_routes.dxf',
    );
    expect(link).toHaveAttribute('download');
    expect(screen.getByText('Трассы приняты (этаж целиком)')).toBeInTheDocument();
  });

  it('идущее задание: ход, без итогов и принятия', () => {
    mount(
      withRoute(
        {},
        routeState({
          params: null,
          job: { status: 'running', attempt: 1, stage: 'route' } as unknown as NonNullable<
            IWorkspaceCadMep['route']
          >['job'],
        }),
      ),
    );
    expect(screen.getByText(/Трассы строятся \(route\)/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Принять трассы/ })).toBeNull();
    expect(api.downloadCadArtifact).not.toHaveBeenCalled();
  });

  it('отказавшее задание показывает код ошибки', () => {
    mount(
      withRoute(
        {},
        routeState({
          params: null,
          job: {
            status: 'failed',
            attempt: 1,
            error_code: 'CAD_MEP_NOT_BUILT',
            error_message: null,
          } as unknown as NonNullable<IWorkspaceCadMep['route']>['job'],
        }),
      ),
    );
    expect(screen.getByRole('alert')).toHaveTextContent('не построены');
  });

  it('«Закрыть трассы» возвращает вид без трасс', () => {
    const value = withRoute();
    mount(value);
    fireEvent.click(screen.getByRole('button', { name: 'Закрыть трассы' }));
    expect(value.onSelectRoute).toHaveBeenCalledWith(null);
  });
});

describe('вкладка «Трассы»: отзыв решений', () => {
  it('одобрение отзывается с подтверждением и причиной', async () => {
    api.revokeCadDecision.mockResolvedValue({ data: decision('view_approval') });
    mount(mep({ approval: decision('view_approval') }));
    fireEvent.click(screen.getByRole('button', { name: 'Отозвать приёмку вида' }));
    expect(api.revokeCadDecision).not.toHaveBeenCalled();
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(screen.getByRole('textbox', { name: 'Причина отзыва' }), {
      target: { value: 'Кликнул случайно' },
    });
    fireEvent.click(screen.getAllByRole('button', { name: 'Отозвать' }).at(-1) as HTMLElement);
    await waitFor(() => expect(api.revokeCadDecision).toHaveBeenCalledTimes(1));
    expect(api.revokeCadDecision.mock.calls[0]?.[0]).toMatchObject({
      path: { decision_id: 'd1' },
      body: { reason: 'Кликнул случайно' },
    });
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
  });

  it('причина необязательна', async () => {
    api.revokeCadDecision.mockResolvedValue({ data: decision('view_approval') });
    mount(mep({ approval: decision('view_approval') }));
    fireEvent.click(screen.getByRole('button', { name: 'Отозвать приёмку вида' }));
    await screen.findByRole('dialog');
    fireEvent.click(screen.getAllByRole('button', { name: 'Отозвать' }).at(-1) as HTMLElement);
    await waitFor(() => expect(api.revokeCadDecision).toHaveBeenCalledTimes(1));
    expect(api.revokeCadDecision.mock.calls[0]?.[0]).toMatchObject({ body: { reason: null } });
  });

  it('отказ сервера показан в окне', async () => {
    api.revokeCadDecision.mockRejectedValue(failure('CAD_ROUTES_ACCEPTED'));
    mount(mep({ approval: decision('view_approval') }));
    fireEvent.click(screen.getByRole('button', { name: 'Отозвать приёмку вида' }));
    await screen.findByRole('dialog');
    fireEvent.click(screen.getAllByRole('button', { name: 'Отозвать' }).at(-1) as HTMLElement);
    expect(await screen.findByText(/сначала отзовите принятие/)).toBeInTheDocument();
  });

  it('пока трассы приняты по этому одобрению, отзыв одобрения закрыт', () => {
    mount(
      mep({
        approval: decision('view_approval'),
        routeJobs: [
          {
            job_id: 'job-route',
            status: 'succeeded',
            attempt: 1,
            created_at: '2026-11-10T10:00:00Z',
            finished_at: null,
            error_code: null,
            floor_elevation_mm: null,
            floor_height_mm: null,
            generator_version: 'cad_mep.v2',
            accepted: true,
            approval_id: 'd1',
            approval_revoked: false,
          },
        ],
      }),
    );
    expect(screen.getByRole('button', { name: 'Отозвать приёмку вида' })).toBeDisabled();
    expect(screen.getByText(/сначала отзовите принятие/)).toBeInTheDocument();
  });

  it('после отзыва снова доступно «Принять вид», история отзывов видна', () => {
    const revoked = {
      ...decision('view_approval'),
      revoked_at: '2026-11-10T11:00:00Z',
      revoked_by_name: 'Инженер Петров',
      revoke_reason: 'Кликнул случайно',
    };
    mount(mep({ approval: null, revokedDecisions: [revoked] }));
    expect(screen.getByRole('button', { name: 'Принять вид' })).toBeEnabled();
    expect(screen.getByTestId('mep-revoked')).toHaveTextContent('Инженер Петров');
    expect(screen.getByTestId('mep-revoked')).toHaveTextContent('Кликнул случайно');
  });

  it('принятие отзывается кнопкой «Отозвать принятие»', async () => {
    api.revokeCadDecision.mockResolvedValue({ data: decision('mep_acceptance') });
    mount(
      mep({
        approval: decision('view_approval'),
        route: routeState({ acceptance: decision('mep_acceptance') }),
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Отозвать принятие' }));
    await screen.findByRole('dialog');
    fireEvent.click(screen.getAllByRole('button', { name: 'Отозвать' }).at(-1) as HTMLElement);
    await waitFor(() => expect(api.revokeCadDecision).toHaveBeenCalledTimes(1));
  });

  it('трассы с отозванным одобрением: пометка и «Принять» закрыто с причиной', () => {
    const route = routeState();
    mount(
      mep({
        approval: null,
        route: {
          ...route,
          job: { ...route.job, approval_revoked: true } as unknown as typeof route.job,
        },
      }),
    );
    expect(screen.getByTestId('mep-approval-revoked')).toHaveTextContent('Приёмка вида отозвана');
    expect(screen.getByRole('button', { name: 'Принять трассы (этаж целиком)' })).toBeDisabled();
    expect(screen.getAllByText(/принять эти трассы нельзя/).length).toBeGreaterThan(0);
  });
});

describe('вкладка «Трассы»: пересчёт и история', () => {
  const routeWith = (job: Record<string, unknown>, patch: Record<string, unknown> = {}) => {
    const base = routeState();
    return mep({
      approval: decision('view_approval'),
      route: {
        ...base,
        job: { ...base.job, ...job } as unknown as typeof base.job,
        ...patch,
      },
    });
  };

  it('форма показывает текущие значения с источником; пересчёт - с подтверждением', async () => {
    api.recomputeCadMepRoutes.mockResolvedValue({ data: { job_id: 'job-route' } });
    mount(
      routeWith({
        floor_elevation_mm: 47600,
        floor_elevation_source: 'observed',
        floor_height_mm: 3300,
        floor_height_source: 'derived',
        route_attempts: [
          {
            attempt: 1,
            status: 'succeeded',
            requested_elevation_mm: null,
            requested_height_mm: null,
          },
        ],
      }),
    );
    expect(screen.getByText(/47600 мм \(из документации\)/)).toBeInTheDocument();
    expect(screen.getByText(/3300 мм \(по соседним этажам\)/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Пересчитать…' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Отметка пола, мм' }), {
      target: { value: '50900' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Пересчитать' }));
    expect(api.recomputeCadMepRoutes).not.toHaveBeenCalled();
    await screen.findByRole('dialog');
    fireEvent.click(screen.getAllByRole('button', { name: 'Пересчитать' }).at(-1) as HTMLElement);
    await waitFor(() => expect(api.recomputeCadMepRoutes).toHaveBeenCalledTimes(1));
    expect(api.recomputeCadMepRoutes.mock.calls[0]?.[0]).toMatchObject({
      path: { job_id: 'job-route' },
      body: { floor_elevation_mm: 50900, floor_height_mm: null },
    });
  });

  it('те же значения, что у текущей попытки: пересчёт доступен с подсказкой (решает сервер)', () => {
    mount(
      routeWith({
        route_attempts: [
          {
            attempt: 1,
            status: 'succeeded',
            requested_elevation_mm: 10000,
            requested_height_mm: 3000,
          },
        ],
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Пересчитать…' }));
    expect(screen.getByRole('button', { name: 'Пересчитать' })).toBeEnabled();
    expect(screen.getByText(/только если обновились правила расчёта/)).toBeInTheDocument();
  });

  it('приняты, считаются или одобрение отозвано - пересчёт закрыт с причиной', () => {
    mount(routeWith({}, { acceptance: decision('mep_acceptance') }));
    expect(screen.getByRole('button', { name: 'Пересчитать…' })).toBeDisabled();
    expect(screen.getByText(/сначала отзовите принятие/)).toBeInTheDocument();
  });

  it('«не найдено в документации»: подсказка и раскрытые поля', () => {
    mount(
      routeWith(
        { status: 'failed', error_code: 'CAD_ELEVATION_NOT_FOUND', route_attempts: [] },
        { params: null },
      ),
    );
    expect(
      screen.getByText(/задайте отметку и высоту вручную/, { selector: '[role="note"]' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Отметка пола, мм' })).toBeInTheDocument();
  });

  it('история расчётов: попытки с запросом и итогом, прошлую можно открыть', async () => {
    mount(
      routeWith({
        attempt: 2,
        result_attempt: 2,
        route_attempts: [
          {
            attempt: 1,
            status: 'succeeded',
            requested_elevation_mm: null,
            requested_height_mm: null,
            requested_at: '2026-11-10T10:00:00Z',
            error_code: null,
            floor_elevation_mm: 47600,
            floor_elevation_source: 'observed',
            floor_height_mm: 3300,
            floor_height_source: 'derived',
          },
          {
            attempt: 2,
            status: 'succeeded',
            requested_elevation_mm: 50900,
            requested_height_mm: null,
            requested_at: '2026-11-10T12:00:00Z',
            error_code: null,
            floor_elevation_mm: 50900,
            floor_elevation_source: 'operator',
            floor_height_mm: 3300,
            floor_height_source: 'derived',
          },
        ],
      }),
    );
    const history = screen.getByTestId('mep-history');
    expect(history).toHaveTextContent('История расчётов (2)');
    expect(history).toHaveTextContent('Запрос: по документации');
    expect(history).toHaveTextContent('пол 50900');
    api.downloadCadArtifact.mockClear();
    fireEvent.click(screen.getByRole('button', { name: 'Открыть на просмотр' }));
    await waitFor(() =>
      expect(api.downloadCadArtifact.mock.calls.some((c) => c[0]?.query?.attempt === 1)).toBe(true),
    );
  });

  it('итоги показывают источник и цитату, а расхождение с документацией выделено', async () => {
    api.downloadCadArtifact.mockResolvedValue({
      data: {
        ...candidate,
        provenance: {
          floor_elevation: {
            value_mm: 40000,
            source: 'operator',
            evidence: 'введено вручную',
          },
          floor_height: {
            value_mm: 3300,
            source: 'derived',
            evidence: 'стр. 81 +47,600 → стр. 82 +50,900',
          },
        },
      },
    });
    mount(routeWith({}));
    const values = await screen.findByRole('list', { name: 'Отметка и высота этажа' });
    expect(values).toHaveTextContent('40000 мм · введено вручную');
    expect(values).toHaveTextContent('стр. 81 +47,600 → стр. 82 +50,900');
    expect(screen.getByText('elevation_mismatch').closest('li')).toHaveClass('border-danger');
  });
});

describe('вкладка «Трассы»: одобрение и роль', () => {
  it('без права на правку «Принять вид» нет, состояние вида сказано', () => {
    mount({ ...mep(), canEdit: false } as IWorkspaceCadMep);
    expect(screen.queryByRole('button', { name: 'Принять вид' })).toBeNull();
    expect(screen.getByText('Вид не принят.')).toBeInTheDocument();
  });

  it('одобренный вид роль без права видит', () => {
    mount({ ...mep({ approval: decision('view_approval') }), canEdit: false } as IWorkspaceCadMep);
    expect(screen.getByTestId('mep-decision')).toHaveTextContent('Вид принят');
  });

  it('после одобрения фокус остаётся на блоке одобрения', async () => {
    api.approveCadView.mockResolvedValue({ data: decision('view_approval') });
    mount(mep());
    const approve = screen.getByRole('button', { name: 'Принять вид' });
    const block = approve.parentElement;
    approve.focus();
    fireEvent.click(approve);
    expect(block).toHaveFocus();
    await waitFor(() => expect(api.approveCadView).toHaveBeenCalledTimes(1));
  });
});

describe('вкладка «Трассы» без права правки', () => {
  const approved = decision('view_approval');

  it('решения и трассы видны; отзыва, построения, пересчёта и принятия нет', () => {
    mount({ ...mep({ approval: approved, route: routeState() }), canEdit: false });
    expect(screen.getByTestId('mep-decision')).toHaveTextContent('Вид принят');
    expect(screen.getByText(/Отметка пола: 10000 мм/)).toBeInTheDocument();
    expect(screen.getByText('Трассы не приняты.')).toBeInTheDocument();
    for (const name of [/Отозвать/, /Построить/, /Пересчитать/, /Принять/]) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
  });

  it('у принятых трасс скачивание остаётся, отзыва принятия нет', () => {
    const route = routeState({ acceptance: decision('mep_acceptance') });
    mount({ ...mep({ approval: approved, route }), canEdit: false });
    expect(screen.getByRole('link', { name: 'Скачать 3D DXF' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Отозвать/ })).toBeNull();
  });

  it('с правом все действия есть', () => {
    mount(mep({ approval: approved, route: routeState() }));
    for (const name of [/Отозвать приёмку вида/, /Построить трассы/, /Пересчитать/, /Принять/]) {
      expect(screen.getByRole('button', { name })).toBeInTheDocument();
    }
  });
});
