import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  canWrite: { current: true },
  compact: { current: false },
  search: { current: '' },
  api: {
    readCadUnderground: vi.fn(),
    createCadUndergroundPart: vi.fn(),
    replaceCadUndergroundPart: vi.fn(),
    deleteCadUndergroundPart: vi.fn(),
    putCadUndergroundDecisions: vi.fn(),
    putCadUndergroundSettings: vi.fn(),
    listCadWaterproofingTemplates: vi.fn(),
    createCadWaterproofingTemplate: vi.fn(),
  },
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...mocks.api,
}));
vi.mock('@/lib/session', () => ({ useHasPermission: () => mocks.canWrite.current }));
vi.mock('@/lib/use-compact', () => ({ useCompact: () => mocks.compact.current }));
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(mocks.search.current),
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock('@/lib/queries', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useMeta: () => ({ isSuccess: true }),
  useFeatures: () => ({ 'cad.export': true }),
  useProject: () => ({ data: { name: 'Объект' } }),
}));
vi.mock('@/components/shell/TopBar', () => ({ TopBar: () => null }));
vi.mock('./useSheetNames', () => ({
  useSheetDocuments: () => [],
  useSheetName: () => ({ document: 'КР', page: 'стр. 1', full: 'КР, стр. 1', workspaceHref: '/w' }),
  pageName: () => 'стр. 1',
}));
/** Лист заменён кнопкой: «проводит» линию из двух точек. */
vi.mock('./UndergroundPlan', () => ({
  UndergroundPlan: ({
    request,
    head,
    sheet,
  }: {
    request: IPlanRequest | null;
    head: ReactNode;
    sheet: SheetRef | null;
  }) => (
    <div data-testid="plan" data-sheet={sheet ? `${sheet.revision_id}:${sheet.page_index}` : ''}>
      {head}
      {request && (
        <button
          type="button"
          onClick={() =>
            request.onDone({
              sheet: { revision_id: 'r1', page_index: 0 },
              points: [
                [0.1, 0.1],
                [0.4, 0.1],
              ],
            })
          }
        >
          провести
        </button>
      )}
    </div>
  ),
}));

import type { ReactNode } from 'react';

import type { IPlanRequest, Ledger, SheetRef } from './types';
import {
  SHA,
  undergroundLedger,
  undergroundPart,
  undergroundTemplate,
  undergroundWall,
} from './underground-fixtures';
import { sheetHref } from '@/lib/vor-fill/sheet-links';

import { UndergroundScreen } from './UndergroundScreen';

const NEXT_SHA = 'b'.repeat(64);
const { api } = mocks;
const serve = (ledger: Ledger) => api.readCadUnderground.mockResolvedValue({ data: ledger });
const outdated = { detail: { code: 'CAD_UNDERGROUND_OUTDATED', message: 'Данные изменили' } };

const open = async () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <UndergroundScreen projectId="p1" />
    </QueryClientProvider>,
  );
  await screen.findByRole('region', { name: 'Итог' });
};
const button = (name: string | RegExp) => screen.getByRole('button', { name });
const plain = (element: HTMLElement) => element.textContent?.replace(/\s/g, ' ') ?? '';
const type = (label: string, value: string) =>
  fireEvent.change(screen.getByRole('textbox', { name: label }), { target: { value } });

beforeEach(() => {
  vi.resetAllMocks();
  mocks.canWrite.current = true;
  mocks.compact.current = false;
  mocks.search.current = '';
  api.listCadWaterproofingTemplates.mockResolvedValue({
    data: [
      undergroundTemplate(),
      undergroundTemplate({ id: 't2', scope: 'rooms', name: 'Душевая' }),
    ],
  });
  serve(undergroundLedger());
});

describe('подземная гидроизоляция: показ', () => {
  it('ничего не принято и не посчитано - слова, а не 0', async () => {
    serve(
      undergroundLedger({
        parts: [undergroundPart({ area_m2: null, reasons: ['calibration_missing'] })],
        warnings: [{ code: 'part_undefined', part_ids: ['slab-1'] }],
      }),
    );
    await open();
    const total = screen.getByRole('region', { name: 'Итог' });
    expect(plain(total)).toContain('пока ничего');
    expect(plain(total)).toContain('Не определено1 участок');
    expect(plain(total)).not.toMatch(/\b0\b/);
    const card = screen.getByRole('listitem', { name: 'Плита 1' });
    expect(plain(card)).toContain('не определено');
    expect(within(card).getByRole('link', { name: /Задать масштаб/ })).toHaveAttribute(
      'href',
      '/w',
    );
    expect(within(card).getByRole('button', { name: 'Принять: Плита 1' })).toBeDisabled();
    expect(screen.getByRole('region', { name: 'Что мешает полноте' })).toHaveTextContent(
      'Нужно доделать: 1 участок',
    );
  });

  it('допущение - отдельной строкой внутри принятого и отметкой на участке', async () => {
    serve(
      undergroundLedger({
        parts: [
          undergroundPart({ decision: 'accepted', counted: true, assumption: true, assumed: true }),
        ],
        totals: {
          ...undergroundLedger().totals,
          accepted: { parts: 2, area_m2: 1300 },
          assumption: { parts: 1, area_m2: 1200.5 },
        },
      }),
    );
    mocks.search.current = 'kind=slab';
    await open();
    const total = plain(screen.getByRole('region', { name: 'Итог' }));
    expect(total).toContain('Принято1 300 м²');
    expect(total).toContain('В том числе допущение · 1 участок1 200,5 м²');
    expect(plain(screen.getByRole('listitem', { name: 'Плита 1' }))).toContain('допущение');
  });

  it('незнакомые коды показаны общей фразой', async () => {
    serve(
      undergroundLedger({
        parts: [undergroundPart({ reasons: ['brand_new'] as never })],
        warnings: [{ code: 'brand_new' as never }],
      }),
    );
    await open();
    expect(screen.getByRole('listitem', { name: 'Плита 1' })).toHaveTextContent(
      'Площадь под вопросом',
    );
    expect(screen.getByRole('region', { name: 'Проверьте' })).toHaveTextContent(
      'Проверьте введённые данные',
    );
  });

  it('ссылка строки ВОР открывает свой раздел и лист', async () => {
    const source = { revision_id: 'r7', page_index: 11, view: null, job_id: null };
    const href = sheetHref('p1', { ...source, label: '', note: null }, 12, 'underground|wall|0a1b');
    const url = new URL(href, 'http://portal.test');
    expect(url.pathname).toBe('/projects/p1/underground');
    mocks.search.current = url.search;
    serve(
      undergroundLedger({
        parts: [
          undergroundPart({ decision: 'accepted' }),
          undergroundWall({ decision: 'accepted' }),
        ],
      }),
    );
    await open();
    expect(screen.getByTestId('plan')).toHaveAttribute('data-sheet', 'r7:11');
    expect(button(/^Стены в грунте/)).toHaveAttribute('aria-expanded', 'true');
    expect(button(/^Низ плиты/)).toHaveAttribute('aria-expanded', 'false');
  });

  it('без права - только просмотр: ни решений, ни форм', async () => {
    mocks.canWrite.current = false;
    serve(undergroundLedger({ parts: [undergroundPart()] }));
    await open();
    await screen.findByRole('listitem', { name: 'Рулонная' });
    expect(screen.getByText(/Только просмотр/)).toBeInTheDocument();
    for (const name of [/^Принять/, /^Не считать/, /^Изменить/, /^Удалить/, /^Добавить/, /Новый/]) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(screen.getByText('−7,200 м')).toBeInTheDocument();
  });

  it('состав мокрых помещений в списке не показан', async () => {
    await open();
    await screen.findByRole('listitem', { name: 'Рулонная' });
    expect(screen.queryByText('Душевая')).toBeNull();
  });
});

describe('подземная гидроизоляция: решения', () => {
  it('«Принять все» берёт только непроверенные с площадью', async () => {
    const parts = [
      undergroundWall(),
      undergroundWall({ id: 'wall-2', name: 'Стена 2' }),
      undergroundWall({
        id: 'wall-3',
        name: 'Стена 3',
        area_m2: null,
        reasons: ['ground_missing'],
      }),
      undergroundWall({ id: 'wall-4', name: 'Стена 4', decision: 'excluded' }),
    ];
    serve(undergroundLedger({ parts }));
    api.putCadUndergroundDecisions.mockResolvedValue({ data: undergroundLedger({ parts }) });
    await open();
    fireEvent.click(button('Принять все: 2'));
    await waitFor(() => expect(api.putCadUndergroundDecisions).toHaveBeenCalledTimes(1));
    expect(api.putCadUndergroundDecisions.mock.calls[0]?.[0]).toMatchObject({
      path: { project_id: 'p1' },
      body: { seen_sha256: SHA, part_ids: ['wall-1', 'wall-2'], decision: 'accepted' },
    });
  });

  it('409 на решении: сообщение и свежая ведомость', async () => {
    serve(undergroundLedger({ parts: [undergroundPart()] }));
    await open();
    serve(undergroundLedger({ sha256: NEXT_SHA, parts: [undergroundPart({ area_m2: 900 })] }));
    api.putCadUndergroundDecisions.mockRejectedValueOnce(outdated);
    fireEvent.click(button('Принять: Плита 1'));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Данные изменились, список обновлён.',
    );
    expect(plain(screen.getByRole('listitem', { name: 'Плита 1' }))).toContain('900 м²');
  });
});

describe('подземная гидроизоляция: форма', () => {
  const fillWall = async () => {
    mocks.search.current = 'kind=wall';
    await open();
    fireEvent.click(button('Добавить: стена'));
    type('Название участка', 'Стена по оси Б');
    type('Отметки земли: отметка 1, м', '158,400');
    type('Источник', 'План благоустройства');
    fireEvent.click(button('Обвести на листе'));
    fireEvent.click(button('провести'));
  };

  it('новая стена уходит с точками и отметками в мм', async () => {
    api.createCadUndergroundPart.mockResolvedValue({
      data: undergroundLedger({ sha256: NEXT_SHA, parts: [undergroundWall({ id: 'new' })] }),
    });
    await fillWall();
    fireEvent.click(button('Сохранить'));
    await waitFor(() => expect(screen.queryByRole('form', { name: /^Новый участок/ })).toBeNull());
    expect(api.createCadUndergroundPart.mock.calls[0]?.[0]).toMatchObject({
      body: {
        seen_sha256: SHA,
        name: 'Стена по оси Б',
        source_note: 'План благоустройства',
        decision: null,
        sheet: { revision_id: 'r1', page_index: 0 },
        points: [
          [0.1, 0.1],
          [0.4, 0.1],
        ],
        params: { kind: 'wall', ground: [{ at_mm: 0, elevation_mm: 158400 }] },
      },
    });
    expect(screen.getByRole('listitem', { name: 'Стена по оси А' })).toBeInTheDocument();
  });

  it('409: набранное остаётся, повтор уходит с новым отпечатком', async () => {
    await fillWall();
    serve(undergroundLedger({ sha256: NEXT_SHA }));
    api.createCadUndergroundPart.mockRejectedValueOnce(outdated);
    fireEvent.click(button('Сохранить'));
    expect(await screen.findByText(/Данные изменились, список обновлён/)).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Название участка' })).toHaveValue('Стена по оси Б');
    expect(screen.getByRole('textbox', { name: 'Отметки земли: отметка 1, м' })).toHaveValue(
      '158,400',
    );
    api.createCadUndergroundPart.mockResolvedValue({
      data: undergroundLedger({ parts: [undergroundWall()] }),
    });
    fireEvent.click(button('Сохранить'));
    await waitFor(() => expect(api.createCadUndergroundPart).toHaveBeenCalledTimes(2));
    expect(api.createCadUndergroundPart.mock.calls[1]?.[0]).toMatchObject({
      body: { seen_sha256: NEXT_SHA, name: 'Стена по оси Б' },
    });
  });

  it('участок изменил другой: предупреждение и «Взять новые данные»', async () => {
    serve(undergroundLedger({ parts: [undergroundWall()] }));
    await open();
    fireEvent.click(button('Изменить: Стена по оси А'));
    type('Источник', 'Мой лист');
    serve(
      undergroundLedger({ sha256: NEXT_SHA, parts: [undergroundWall({ source_note: 'Чужой' })] }),
    );
    api.replaceCadUndergroundPart.mockRejectedValueOnce(outdated);
    fireEvent.click(button('Сохранить'));
    expect(await screen.findByText(/Участок уже изменили/)).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Источник' })).toHaveValue('Мой лист');
    fireEvent.click(button('Взять новые данные'));
    expect(screen.getByRole('textbox', { name: 'Источник' })).toHaveValue('Чужой');
  });

  it('без обводки не сохраняется', async () => {
    await open();
    fireEvent.click(button('Добавить: плита'));
    fireEvent.click(button('Сохранить'));
    expect(screen.getByRole('alert')).toHaveTextContent('Обведите участок на листе.');
    expect(api.createCadUndergroundPart).not.toHaveBeenCalled();
  });

  it('на телефоне обводить нельзя, скосы вводить можно', async () => {
    mocks.compact.current = true;
    await open();
    expect(screen.queryByTestId('plan')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Добавить: плита' })).toBeNull();
    fireEvent.click(button(/^Скосы и приямки/));
    expect(button('Добавить: скосы')).toBeEnabled();
    fireEvent.click(button('Открыть лист'));
    fireEvent.click(button('К списку'));
    expect(screen.queryByTestId('plan')).toBeNull();
  });
});

describe('подземная гидроизоляция: настройки', () => {
  it('отметки уходят в мм вместе с прежними стыками', async () => {
    const joints: Ledger['settings']['joints'] = [
      {
        mode: 'separate',
        first: { revision_id: 'r1', page_index: 0 },
        second: { revision_id: 'r1', page_index: 1 },
        keep: null,
      },
    ];
    const base = undergroundLedger();
    serve({ ...base, settings: { ...base.settings, joints } });
    api.putCadUndergroundSettings.mockResolvedValue({ data: base });
    await open();
    type('Верх плиты, м', '-6,9');
    type('Заведение на стены выше земли, мм', '');
    fireEvent.click(button('Сохранить'));
    await waitFor(() => expect(api.putCadUndergroundSettings).toHaveBeenCalled());
    expect(api.putCadUndergroundSettings.mock.calls[0]?.[0]).toMatchObject({
      body: {
        seen_sha256: SHA,
        zero_abs_mm: 160000,
        raise_mm: null,
        slab_top_mm: -6900,
        joints,
      },
    });
  });

  it('новый состав создаётся в области подземной части без помещений', async () => {
    api.createCadWaterproofingTemplate.mockResolvedValue({ data: undergroundTemplate() });
    await open();
    await screen.findByRole('listitem', { name: 'Рулонная' });
    fireEvent.click(button('Новый состав'));
    type('Название состава', 'Мембрана');
    type('Работа', 'Устройство');
    type('Материал', 'Мембрана ПВХ');
    type('Число слоёв', '1');
    fireEvent.change(screen.getByRole('combobox', { name: 'Основание' }), {
      target: { value: 'requirement' },
    });
    fireEvent.click(button('Создать состав'));
    await waitFor(() => expect(api.createCadWaterproofingTemplate).toHaveBeenCalled());
    expect(api.createCadWaterproofingTemplate.mock.calls[0]?.[0].body).toEqual({
      scope: 'underground',
      name: 'Мембрана',
      work: 'Устройство',
      material: 'Мембрана ПВХ',
      coats: 1,
      thickness_mm: null,
      basis: 'requirement',
    });
  });
});
