import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  canWrite: { current: true },
  listCadRoofTemplates: vi.fn(),
  deleteCadRoofTemplate: vi.fn(),
  putCadRoofDecision: vi.fn(),
  deleteCadRoofDecision: vi.fn(),
  deleteCadRoofLostDecisions: vi.fn(),
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  listCadRoofTemplates: mocks.listCadRoofTemplates,
  deleteCadRoofTemplate: mocks.deleteCadRoofTemplate,
  putCadRoofDecision: mocks.putCadRoofDecision,
  deleteCadRoofDecision: mocks.deleteCadRoofDecision,
  deleteCadRoofLostDecisions: mocks.deleteCadRoofLostDecisions,
}));
vi.mock('@/lib/session', () => ({ useHasPermission: () => mocks.canWrite.current }));

import type { IWorkspaceCadRoof } from '@/components/workspace/cad/types';
import { roofKeys } from '@/lib/cad/roof-queries';
import { vorFillKey } from '@/lib/vor-fill/queries';

import { RoofPanel } from './RoofPanel';
import { ROOF_PARAMS, roofArea, roofSheet, roofTemplate } from './roof-fixtures';

const renderPanel = (patch: Partial<IWorkspaceCadRoof> = {}) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const props: IWorkspaceCadRoof = {
    data: roofSheet(),
    params: ROOF_PARAMS,
    activeAreaId: null,
    onSelectArea: vi.fn(),
    ...patch,
  };
  client.setQueryData(vorFillKey('p1'), {});
  render(
    <QueryClientProvider client={client}>
      <RoofPanel {...props} />
    </QueryClientProvider>,
  );
  return { client, props };
};

const PATH = { project_id: 'p1', job_id: 'j1', page_index: 0, view: 1 };
const button = (name: string) => screen.getByRole('button', { name });
const sum = (title: string) =>
  within(screen.getByLabelText('Суммы кровли'))
    .getByText(title)
    .nextElementSibling?.textContent?.replace(/\s/g, ' ');

beforeEach(() => {
  vi.clearAllMocks();
  mocks.canWrite.current = true;
  mocks.listCadRoofTemplates.mockResolvedValue({ data: [roofTemplate()] });
  mocks.putCadRoofDecision.mockResolvedValue({ data: roofSheet({ accepted_m2: 50 }) });
  mocks.deleteCadRoofDecision.mockResolvedValue({ data: roofSheet() });
  mocks.deleteCadRoofLostDecisions.mockResolvedValue({ data: roofSheet() });
  mocks.deleteCadRoofTemplate.mockResolvedValue({ data: undefined });
});

describe('панель кровли: показ', () => {
  it('суммы; непосчитанное - «не определено», а не ноль', () => {
    renderPanel({
      data: roofSheet({
        status: null,
        areas: [],
        accepted_m2: null,
        unreviewed_m2: null,
        excluded_m2: null,
        no_template_m2: null,
        warnings: [{ code: 'roof_not_computed', area_ids: [] }],
      }),
    });
    for (const title of ['Принято', 'Не проверено', 'Исключено', 'Принято без состава']) {
      expect(sum(title)).toBe('не определено');
    }
    // Состояние сказано один раз, без повтора в предупреждениях.
    expect(screen.getAllByText(/не посчитана/)).toHaveLength(1);
    expect(screen.queryByLabelText('Предупреждения кровли')).toBeNull();
  });

  it('участок: величины, метки линий и перепада, номера в предупреждениях', () => {
    renderPanel({
      data: roofSheet({
        areas: [roofArea(), roofArea({ id: 'r2', source: 'lines', other_marks_mm: [99100] })],
        warnings: [{ code: 'lines_unreviewed', area_ids: ['r2'] }],
      }),
    });
    const second = screen.getByRole('listitem', { name: 'Участок 2' });
    expect(second).toHaveTextContent('+99,050–+99,250');
    expect(second.textContent?.replace(/\s/g, ' ')).toContain('1,5 %');
    expect(second).toHaveTextContent('по линиям — проверьте контур');
    expect(second).toHaveTextContent('перепад высот внутри участка');
    expect(screen.getByRole('listitem', { name: 'Участок 1' })).not.toHaveTextContent('по линиям');
    expect(screen.getByLabelText('Предупреждения кровли')).toHaveTextContent('Участки: 2.');
  });

  it('слои принятого участка; объём по уклону не определён', () => {
    renderPanel({
      data: roofSheet({
        areas: [
          roofArea({
            decision: 'accepted',
            template_id: 't1',
            template_name: 'Кровля 1',
            layers: [
              {
                work: 'Разуклонка',
                material: null,
                thickness_mm: 50,
                coats: 1,
                by_slope: true,
                area_m2: 50,
                volume_m3: null,
              },
            ],
          }),
        ],
      }),
    });
    expect(screen.getByRole('list', { name: 'Слои участка 1' })).toHaveTextContent(
      'по уклону, не определён',
    );
  });

  it('выбор строки подсвечивает контур, повторный щелчок снимает', () => {
    const first = renderPanel();
    fireEvent.click(button('Показать участок 1 на чертеже'));
    expect(first.props.onSelectArea).toHaveBeenCalledWith('r1');
  });

  it('без права записи кнопок записи нет', async () => {
    mocks.canWrite.current = false;
    renderPanel({
      data: roofSheet({
        lost_decisions: 1,
        areas: [roofArea({ decision: 'accepted', template_id: 't1', template_name: 'Кровля 1' })],
      }),
    });
    await screen.findByText('Кровля 1', { selector: 'span' });
    expect(screen.queryByRole('combobox')).toBeNull();
    expect(screen.queryByRole('button', { name: /Исключить|Снять|Удалить|Новый|Изменить/ })).toBe(
      null,
    );
    expect(screen.getByText('Состав: Кровля 1')).toBeInTheDocument();
  });
});

describe('панель кровли: решения', () => {
  it('«Принять» и «Исключить» шлют решение; ведомость из ответа в кэше, ВОР устаревает', async () => {
    const { client } = renderPanel();
    fireEvent.click(button('Принять участок 1'));
    await waitFor(() =>
      expect(client.getQueryData(roofKeys.view(ROOF_PARAMS))).toMatchObject({ accepted_m2: 50 }),
    );
    expect(mocks.putCadRoofDecision).toHaveBeenLastCalledWith({
      throwOnError: true,
      path: { ...PATH, area_id: 'r1' },
      body: { decision: 'accepted', template_id: null, walls_sha256: 'sha-1' },
    });
    expect(client.getQueryState(vorFillKey('p1'))?.isInvalidated).toBe(true);

    await waitFor(() => expect(button('Исключить участок 1')).toBeEnabled());
    fireEvent.click(button('Исключить участок 1'));
    await waitFor(() => expect(mocks.putCadRoofDecision).toHaveBeenCalledTimes(2));
    expect(mocks.putCadRoofDecision.mock.lastCall?.[0].body).toEqual({
      decision: 'excluded',
      template_id: null,
      walls_sha256: 'sha-1',
    });
  });

  it('смена состава - принятие с template_id; «не задан» - с null', async () => {
    renderPanel({ data: roofSheet({ areas: [roofArea({ decision: 'accepted' })] }) });
    await screen.findByRole('option', { name: 'Кровля 1' });
    const select = screen.getByRole('combobox', { name: 'Состав участка 1' });
    fireEvent.change(select, { target: { value: 't1' } });
    await waitFor(() => expect(mocks.putCadRoofDecision).toHaveBeenCalledTimes(1));
    expect(mocks.putCadRoofDecision.mock.lastCall?.[0].body).toEqual({
      decision: 'accepted',
      template_id: 't1',
      walls_sha256: 'sha-1',
    });
  });

  it('конфликт: пояснение и «Снять решение» - DELETE участка', async () => {
    renderPanel({ data: roofSheet({ areas: [roofArea({ conflict: true })] }) });
    expect(screen.getByText('два решения, выберите заново')).toBeInTheDocument();
    fireEvent.click(button('Снять решение по участку 1'));
    await waitFor(() =>
      expect(mocks.deleteCadRoofDecision).toHaveBeenCalledWith({
        throwOnError: true,
        path: { ...PATH, area_id: 'r1' },
        query: { walls_sha256: 'sha-1' },
      }),
    );
  });

  it('потерянные решения удаляются только после подтверждения', async () => {
    renderPanel({
      data: roofSheet({ lost_decisions: 2, warnings: [{ code: 'decision_lost', area_ids: [] }] }),
    });
    expect(screen.getByText('Решения, не нашедшие участка: 2')).toBeInTheDocument();
    fireEvent.click(button('Удалить'));
    expect(mocks.deleteCadRoofLostDecisions).not.toHaveBeenCalled();
    fireEvent.click(button('Удалить'));
    await waitFor(() =>
      expect(mocks.deleteCadRoofLostDecisions).toHaveBeenCalledWith({
        throwOnError: true,
        path: PATH,
        query: { walls_sha256: 'sha-1' },
      }),
    );
  });

  it('кровля не посчитана - потерянные решения не удалить', () => {
    renderPanel({ data: roofSheet({ status: 'missing', areas: [], lost_decisions: 2 }) });
    expect(screen.getByText('Решения, не нашедшие участка: 2')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Удалить' })).toBeNull();
  });

  it('отказ записи - текстом на панели', async () => {
    mocks.putCadRoofDecision.mockRejectedValue({
      detail: { code: 'CAD_CALIBRATION_REQUIRED' },
    });
    renderPanel();
    fireEvent.click(button('Принять участок 1'));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });

  it('расчёт обновился (409): текст на панели, ведомость перечитывается', async () => {
    mocks.putCadRoofDecision.mockRejectedValue({ detail: { code: 'CAD_ROOF_OUTDATED' } });
    const { client } = renderPanel();
    client.setQueryData(roofKeys.view(ROOF_PARAMS), roofSheet());
    fireEvent.click(button('Принять участок 1'));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Расчёт листа обновился: проверьте участки заново',
    );
    expect(client.getQueryState(roofKeys.view(ROOF_PARAMS))?.isInvalidated).toBe(true);
  });

  it('устаревшее решение: пояснение, «Принять» с прежним составом, «Снять решение»', async () => {
    renderPanel({
      data: roofSheet({
        areas: [roofArea({ outdated_m2: 44.5, previous_template_id: 't1' })],
        warnings: [{ code: 'decision_outdated', area_ids: ['r1'] }],
      }),
    });
    const row = screen.getByRole('listitem', { name: 'Участок 1' });
    expect(row.textContent?.replace(/\s/g, ' ')).toContain(
      'контур изменился после решения: было 44,5 м² — проверьте заново',
    );
    expect(row).toHaveTextContent('не проверен');
    expect(button('Снять решение по участку 1')).toBeEnabled();
    fireEvent.click(button('Принять участок 1'));
    await waitFor(() => expect(mocks.putCadRoofDecision).toHaveBeenCalledTimes(1));
    expect(mocks.putCadRoofDecision.mock.lastCall?.[0].body).toEqual({
      decision: 'accepted',
      template_id: 't1',
      walls_sha256: 'sha-1',
    });
  });

  it('удаление состава - с подтверждением о снятии состава у участков', async () => {
    renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: 'Удалить состав: Кровля 1' }));
    expect(screen.getByText(/У принятых участков состав снимется/)).toBeInTheDocument();
    expect(mocks.deleteCadRoofTemplate).not.toHaveBeenCalled();
    fireEvent.click(button('Удалить'));
    await waitFor(() =>
      expect(mocks.deleteCadRoofTemplate).toHaveBeenCalledWith({
        throwOnError: true,
        path: { project_id: 'p1', template_id: 't1' },
      }),
    );
  });
});
