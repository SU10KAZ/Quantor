import type { ClashItemRead, ClashReportRead } from '@quantor/api-client';
import { client } from '@quantor/api-client/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { clashMeasured, isClashesEnabled } from '@/lib/cad/clashes-queries';

import { ClashReportsPanel } from './ClashReportsPanel';
import { RemarkTabs } from './RemarkTabs';

const state = vi.hoisted(() => ({ canRemark: true }));

vi.mock('@/lib/session', async (original) => ({
  ...(await original<object>()),
  useHasPermission: () => state.canRemark,
}));

const clash = (changes: Partial<ClashItemRead>): ClashItemRead => ({
  clash_id: 'CL-0001',
  clash_fingerprint: 'a'.repeat(24),
  clash_type: 'MONOLITH_CONCRETE_OFFSET',
  severity: 'blocker',
  decision_state: 'draft',
  floor_label: 'Этаж 1',
  group_key: 'Секция 1',
  elevation_mm: 0,
  axes_label: 'А-Б / 1-2',
  cx_mm: 0,
  cy_mm: 0,
  ar_sheet_ref: null,
  kr_sheet_ref: null,
  ar_bbox_pt: [1, 2, 3, 4],
  measured_value: 45.5,
  tolerance_value: 20,
  global_id_ar: '0AbCdEfGhIjKlMnOpQrStU',
  global_id_kr: null,
  description: 'Стена смещена',
  recommendation: 'Проверить привязку стены',
  ...changes,
});

const WALL = clash({});
const DOOR = clash({
  clash_id: 'CL-0002',
  clash_fingerprint: 'b'.repeat(24),
  clash_type: 'DOOR_IN_KR_CONCRETE',
  severity: 'major',
  ar_bbox_pt: null,
  description: 'Дверь попадает в стену',
});

const REPORT: ClashReportRead = {
  project_id: 'p1',
  computed_at: '2026-12-30T10:00:00Z',
  submission_ready: false,
  inputs: {},
  summary: {
    proven_floors: 1,
    held_floors: 1,
    confirmed: 2,
    by_severity: { blocker: 1, major: 1 },
    by_type: {},
  },
  clashes: [WALL, DOOR],
  holds: [
    {
      floor_label: 'Этаж 2',
      group_key: 'Секция 1',
      elevation_mm: 3000,
      ar_sheet_ref: null,
      kr_sheet_ref: null,
      reason: 'AXES_TOO_FEW',
      detail: 'Мало общих осей',
    },
  ],
  skipped_checks: [
    {
      clash_type: 'STAIR_OPENING_MISMATCH',
      floor_label: 'Этаж 1',
      group_key: 'Секция 1',
      elevation_mm: 0,
      ar_sheet_ref: null,
      kr_sheet_ref: null,
      detail: 'Нет данных о лестнице',
    },
  ],
};

const get = vi.spyOn(client, 'get');
const post = vi.spyOn(client, 'post');

const reply = (report: ClashReportRead) => get.mockResolvedValue({ data: report } as never);
const refuse = (code: string) => get.mockRejectedValue({ detail: { code } });

const mount = () => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <ClashReportsPanel projectId="p1" />
    </QueryClientProvider>,
  );
  return userEvent.setup();
};

const card = (id: string) => screen.findByRole('article', { name: new RegExp(id) });
const cards = () => screen.queryAllByRole('article').map((item) => item.getAttribute('aria-label'));
const typeSelect = () => screen.getByRole('combobox', { name: 'Тип коллизии' });

beforeEach(() => {
  state.canRemark = true;
  reply(REPORT);
  post.mockResolvedValue({
    data: { clash_fingerprint: WALL.clash_fingerprint, state: 'promoted' },
  } as never);
});

afterEach(() => {
  get.mockReset();
  post.mockReset();
});

describe('Отчёт о коллизиях', () => {
  it('предупреждает о неполной проверке и показывает сводку', async () => {
    mount();
    const banner = await screen.findByRole('note');
    expect(banner).toHaveTextContent('Отчёт не является полной проверкой (HOLD_DO_NOT_GUESS)');
    expect(banner).toHaveTextContent('Не сверено: 1, пропущено проверок: 1');
    const summary = screen.getByRole('list', { name: 'Сводка' });
    expect(summary).toHaveTextContent('Критическая: 1');
    expect(summary).toHaveTextContent('Незначительная: 0');
    expect(summary).toHaveTextContent('HOLD: 1');
    expect(screen.getByText(/submission_ready=false/)).toBeInTheDocument();
  });

  it('без пропусков не предупреждает, неизвестное число не показывает нулём', async () => {
    reply({
      ...REPORT,
      summary: { ...REPORT.summary, confirmed: null, by_severity: {} },
      clashes: [],
      holds: [],
      skipped_checks: [],
    });
    mount();
    const summary = await screen.findByRole('list', { name: 'Сводка' });
    expect(summary).toHaveTextContent('Критическая: не определено');
    expect(screen.queryByRole('note')).not.toBeInTheDocument();
  });

  it('показывает данные коллизии', async () => {
    mount();
    const wall = await card('CL-0001');
    expect(wall).toHaveTextContent('Монолит АР и КР не совпадает');
    expect(wall).toHaveTextContent('Не проверено человеком');
    expect(wall).toHaveTextContent('А-Б / 1-2');
    expect(wall).toHaveTextContent('45,5 мм при допуске 20 мм');
    expect(wall).toHaveTextContent('Проверить привязку стены');
    expect(wall).toHaveTextContent('0AbCdEfGhIjKlMnOpQrStU');
    expect(wall).toHaveTextContent('нет в IFC');
  });

  it('перекрытие шахты измеряется в м²', () => {
    const shaft = clash({
      clash_type: 'SHAFT_BLOCKED_BY_SLAB',
      measured_value: 0.5,
      tolerance_value: 0.05,
    });
    expect(clashMeasured(shaft)).toBe('0,5 м² при допуске 0,05 м²');
    expect(clashMeasured(clash({ measured_value: null }))).toBeNull();
  });

  it('фильтрует по важности и типу, пустой фильтр сбрасывается', async () => {
    const user = mount();
    await card('CL-0001');
    await user.click(screen.getByRole('button', { name: 'Существенная' }));
    expect(cards()).toEqual(['CL-0002. Дверь в бетоне КР']);

    await user.selectOptions(typeSelect(), 'AXIS_OFFSET');
    expect(cards()).toEqual([]);
    await user.click(screen.getByRole('button', { name: 'Сбросить фильтры' }));
    expect(cards()).toHaveLength(2);

    await user.selectOptions(typeSelect(), 'MONOLITH_CONCRETE_OFFSET');
    expect(cards()).toEqual(['CL-0001. Монолит АР и КР не совпадает']);
  });

  it('фильтр HOLD оставляет только несверенные места', async () => {
    const user = mount();
    await card('CL-0001');
    expect(screen.getByText('Мало общих осей')).not.toBeVisible();
    await user.click(screen.getByRole('checkbox', { name: 'Только не сверенные (HOLD)' }));
    expect(cards()).toEqual([]);
    expect(screen.getByText('Мало общих осей')).toBeVisible();
    expect(screen.queryByText('Нет данных о лестнице')).not.toBeInTheDocument();
  });

  it('создаёт замечание и перечитывает отчёт', async () => {
    const user = mount();
    const wall = await card('CL-0001');
    reply({ ...REPORT, clashes: [{ ...WALL, decision_state: 'promoted' }, DOOR] });
    await user.click(within(wall).getByRole('button', { name: 'Создать замечание' }));

    expect(await within(wall).findByText('Передано в замечания')).toBeInTheDocument();
    expect(post).toHaveBeenCalledTimes(1);
    expect(post.mock.calls[0]?.[0]).toMatchObject({
      url: '/api/v1/projects/{project_id}/cad/clashes/{fingerprint}/promote',
      path: { project_id: 'p1', fingerprint: WALL.clash_fingerprint },
    });
    expect(within(wall).getByRole('button', { name: 'Создать замечание' })).toBeDisabled();
  });

  it('без места на листе АР замечание не создать', async () => {
    mount();
    const button = within(await card('CL-0002')).getByRole('button', { name: 'Создать замечание' });
    expect(button).toBeDisabled();
    expect(button).toHaveAccessibleDescription(/Место на листе АР не определено/);
  });

  it('отклоняет только с причиной', async () => {
    const user = mount();
    const wall = await card('CL-0001');
    await user.click(within(wall).getByRole('button', { name: 'Отклонить' }));
    const confirm = within(wall).getByRole('button', { name: 'Подтвердить отклонение' });
    expect(confirm).toBeDisabled();

    reply({ ...REPORT, clashes: [{ ...WALL, decision_state: 'dismissed' }, DOOR] });
    await user.type(
      within(wall).getByRole('textbox', { name: 'Причина отклонения' }),
      ' Учтено в проекте ',
    );
    await user.click(confirm);

    await waitFor(() =>
      expect(within(wall).getByRole('button', { name: 'Отклонить' })).toBeDisabled(),
    );
    expect(post.mock.calls[0]?.[0]).toMatchObject({
      url: '/api/v1/projects/{project_id}/cad/clashes/{fingerprint}/dismiss',
      path: { project_id: 'p1', fingerprint: WALL.clash_fingerprint },
      body: { reason: 'Учтено в проекте' },
    });
    expect(within(wall).queryByRole('textbox')).not.toBeInTheDocument();
  });

  it('отказ записи виден у коллизии', async () => {
    post.mockRejectedValue({ detail: { code: 'PERMISSION_DENIED' } });
    const user = mount();
    const wall = await card('CL-0001');
    await user.click(within(wall).getByRole('button', { name: 'Создать замечание' }));
    expect(await within(wall).findByRole('alert')).toHaveTextContent(
      'Решение не записано. Недостаточно прав для этого действия.',
    );
  });

  it('без права на замечания - только просмотр', async () => {
    state.canRemark = false;
    mount();
    const wall = await card('CL-0001');
    expect(within(wall).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.getByText('Только просмотр')).toBeInTheDocument();
  });

  it('даёт ссылки на выгрузки', async () => {
    mount();
    const group = await screen.findByRole('group', { name: 'Скачать отчёт' });
    const links = within(group)
      .getAllByRole('link')
      .map((link) => [link.textContent, link.getAttribute('href')]);
    expect(links).toEqual([
      ['HTML', expect.stringMatching(/\/api\/v1\/projects\/p1\/cad\/clashes\/html$/)],
      ['XLSX', expect.stringMatching(/\/cad\/clashes\/xlsx$/)],
      ['BCF 2.1', expect.stringMatching(/\/cad\/clashes\/bcfzip$/)],
    ]);
  });

  it('404 - отчёт ещё не рассчитан', async () => {
    refuse('NOT_FOUND');
    mount();
    expect(await screen.findByText('Отчёта о коллизиях пока нет')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('403 - нет доступа, повтор не предлагается', async () => {
    refuse('PERMISSION_DENIED');
    mount();
    expect(await screen.findByRole('alert')).toHaveTextContent('Нет доступа к отчёту о коллизиях');
    expect(screen.queryByRole('button', { name: 'Повторить' })).not.toBeInTheDocument();
  });

  it('обрыв связи - повтор загружает отчёт', async () => {
    get.mockRejectedValue(new TypeError('Failed to fetch'));
    const user = mount();
    expect(await screen.findByRole('alert')).toHaveTextContent('NETWORK_ERROR');
    reply(REPORT);
    await user.click(screen.getByRole('button', { name: 'Повторить' }));
    expect(await card('CL-0001')).toBeInTheDocument();
  });
});

describe('Вкладка коллизий', () => {
  it('открыта только явно включённым флагом', () => {
    expect(isClashesEnabled({})).toBe(false);
    expect(isClashesEnabled({ 'cad.clashes': false })).toBe(false);
    expect(isClashesEnabled({ 'cad.clashes': true })).toBe(true);
  });

  it('появляется в разделе только при включённом флаге', () => {
    const { rerender } = render(<RemarkTabs projectId="p1" current="list" />);
    expect(screen.queryByRole('link', { name: 'Коллизии АР↔КР' })).not.toBeInTheDocument();
    rerender(<RemarkTabs projectId="p1" current="clashes" clashes />);
    const tab = screen.getByRole('link', { name: 'Коллизии АР↔КР' });
    expect(tab).toHaveAttribute('href', '/projects/p1/remarks?tab=clashes');
    expect(tab).toHaveAttribute('aria-current', 'page');
  });
});
