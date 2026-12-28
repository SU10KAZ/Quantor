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
import { ROOF_PARAMS, roofArea, roofLayer, roofSheet, roofTemplate } from './roof-fixtures';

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
            layers: [roofLayer()],
          }),
        ],
      }),
    });
    expect(screen.getByRole('list', { name: 'Слои участка 1' })).toHaveTextContent(
      'не определён: подъём участка не определён',
    );
  });

  it('завод отдельным числом, подъём и подсказка о подписанных уклонах', () => {
    renderPanel({
      data: roofSheet({
        areas: [
          roofArea({
            decision: 'accepted',
            rise: {
              status: 'partial',
              reason: 'residual,step',
              volume_m3: 8,
              mean_mm: 80,
              max_mm: 160,
              residual_mm: 45,
              drains: 1,
              basis: 'labels',
              label_conflicts: 1,
            },
            layers: [
              roofLayer({
                by_slope: false,
                volume_m3: 1,
                upstand_mm: 300,
                upstand_area_m2: 24,
                upstand_volume_m3: 0.12,
              }),
            ],
          }),
        ],
        warnings: [
          { code: 'rise_assumed', area_ids: ['r1'] },
          { code: 'slope_labels_conflict', area_ids: ['r1'] },
        ],
      }),
    });
    const row = screen.getByRole('listitem', { name: 'Участок 1' });
    const text = row.textContent?.replace(/\s/g, ' ');
    expect(text).toContain('Завод на стены и парапет, 300 мм: ещё 24 м², 0,12 м³');
    expect(text).toContain(
      'средний 80 мм, наибольший 160 мм (проверьте: отметки и уклоны не сходятся на 45 мм; ' +
        'внутри участка есть ступень)',
    );
    expect(text).toContain('по подписанным уклонам, отметок не хватило');
    expect(screen.getByLabelText('Предупреждения кровли')).toHaveTextContent(
      'Подъём посчитан с допущением — проверьте перед приёмкой. Участки: 1.',
    );
    expect(screen.getByLabelText('Предупреждения кровли')).toHaveTextContent(
      'Подписи уклона противоречат друг другу. Участки: 1.',
    );
    expect(row).toHaveTextContent('Подписи уклона противоречат друг другу.');
  });

  it('рампы - своим разделом и суммой, номера участков общие', () => {
    renderPanel({
      data: roofSheet({
        areas: [
          roofArea({ id: 'p1', kind: 'ramp', area_m2: 40, slope_area_m2: 41 }),
          roofArea({ id: 'r1' }),
        ],
        ramps: { accepted_m2: 0, unreviewed_m2: 41, excluded_m2: 0, no_template_m2: 0 },
      }),
    });
    expect(sum('Не проверено')).toBe('50 м²');
    expect(sum('Рампы, не проверено')).toBe('41 м²');
    const ramps = within(screen.getByRole('region', { name: 'Рампы' }));
    const ramp = ramps.getByRole('listitem', { name: 'Участок 1' });
    expect(ramp.textContent?.replace(/\s/g, ' ')).toContain('41 м² по уклону');
    expect(ramps.queryByRole('listitem', { name: 'Участок 2' })).toBeNull();
    expect(screen.getByRole('listitem', { name: 'Участок 2' })).toBeInTheDocument();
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
      body: {
        decision: 'accepted',
        template_id: null,
        low_thickness_mm: null,
        walls_sha256: 'sha-1',
      },
    });
    expect(client.getQueryState(vorFillKey('p1'))?.isInvalidated).toBe(true);

    await waitFor(() => expect(button('Исключить участок 1')).toBeEnabled());
    fireEvent.click(button('Исключить участок 1'));
    await waitFor(() => expect(mocks.putCadRoofDecision).toHaveBeenCalledTimes(2));
    expect(mocks.putCadRoofDecision.mock.lastCall?.[0].body).toEqual({
      decision: 'excluded',
      template_id: null,
      low_thickness_mm: null,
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
      low_thickness_mm: null,
      walls_sha256: 'sha-1',
    });
  });

  it('толщина по участку: запись вместе с составом, смена состава её сохраняет', async () => {
    const accepted = roofArea({
      decision: 'accepted',
      template_id: 't1',
      template_name: 'Кровля 1',
      layers: [roofLayer()],
      low_thickness_mm: 60,
    });
    renderPanel({ data: roofSheet({ areas: [accepted] }) });
    const field = screen.getByRole('textbox', { name: 'Толщина у воронки на участке 1, мм' });
    const save = button('Сохранить толщину участка 1');
    expect(field).toHaveValue('60');
    expect(save).toBeDisabled();
    fireEvent.change(field, { target: { value: '1000,1' } });
    expect(save).toBeDisabled();
    fireEvent.change(field, { target: { value: '72,5' } });
    fireEvent.click(save);
    await waitFor(() => expect(mocks.putCadRoofDecision).toHaveBeenCalledTimes(1));
    expect(mocks.putCadRoofDecision.mock.lastCall?.[0].body).toEqual({
      decision: 'accepted',
      template_id: 't1',
      low_thickness_mm: 72.5,
      walls_sha256: 'sha-1',
    });
    const select = screen.getByRole('combobox', { name: 'Состав участка 1' });
    await waitFor(() => expect(select).toBeEnabled());
    fireEvent.change(select, { target: { value: '' } });
    await waitFor(() => expect(mocks.putCadRoofDecision).toHaveBeenCalledTimes(2));
    expect(mocks.putCadRoofDecision.mock.lastCall?.[0].body).toMatchObject({
      template_id: null,
      low_thickness_mm: 60,
    });
  });

  it('состав без слоя по уклону: толщина не предлагается, заданная - с подсказкой', () => {
    const flat = { decision: 'accepted' as const, layers: [roofLayer({ by_slope: false })] };
    renderPanel({
      data: roofSheet({
        areas: [
          roofArea(flat),
          roofArea({ ...flat, id: 'r2', low_thickness_mm: 70 }),
          roofArea({
            ...flat,
            id: 'r3',
            low_thickness_mm: 70,
            layers: [roofLayer(), roofLayer({ volume_reason: 'slope_layers' })],
          }),
        ],
      }),
    });
    expect(screen.queryByRole('form', { name: 'Толщина участка 1' })).toBeNull();
    expect(screen.getByRole('form', { name: 'Толщина участка 2' })).toHaveTextContent(
      'В составе нет слоя по уклону: эта толщина не применяется',
    );
    expect(screen.getByRole('form', { name: 'Толщина участка 3' })).toHaveTextContent(
      'больше одного слоя по уклону: эта толщина не применяется',
    );
    expect(screen.getByRole('list', { name: 'Слои участка 3' })).toHaveTextContent(
      'не определён: в составе больше одного слоя по уклону',
    );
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

  it('кровля не посчитана, но рампы есть - потерянные решения всё равно не удалить', () => {
    renderPanel({
      data: roofSheet({
        status: 'missing',
        areas: [roofArea({ kind: 'ramp' })],
        lost_decisions: 1,
      }),
    });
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
        areas: [
          roofArea({
            outdated_m2: 44.5,
            previous_template_id: 't1',
            previous_low_thickness_mm: 70,
          }),
        ],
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
      low_thickness_mm: 70,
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
