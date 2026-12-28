import { act, fireEvent, render, screen, within } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { pipelineSheet, pipelineView, stage } from '@/components/workspace/cad/pipeline-fixtures';
import type { IWorkspaceSheetApproval } from '@/components/workspace/cad/types';

import { DecisionBar } from './decision-fixture';

const mocks = vi.hoisted(() => ({ create: vi.fn() }));
vi.mock('@/lib/cad/queries', () => ({
  useCreateCadJob: () => ({ mutate: mocks.create, isPending: false }),
}));

const mount = (
  patch: Partial<IWorkspaceSheetApproval> = {},
  props: Partial<ComponentProps<typeof DecisionBar>> = {},
) => {
  const handlers = {
    onApprove: vi.fn(),
    onNext: vi.fn(),
    onBack: vi.fn(),
    onOpenRemarks: vi.fn(),
  };
  render(
    <DecisionBar
      approval={{
        reviewed: false,
        nextLabel: 'лист 7',
        block: null,
        hasOpenRemarks: false,
        pending: false,
        error: null,
        justApproved: null,
        ...handlers,
        ...patch,
      }}
      {...props}
    />,
  );
  return handlers;
};

const button = (name: string | RegExp) => screen.getByRole('button', { name });
const primary = () =>
  screen.queryAllByRole('button').filter((item) => item.className.includes('bg-accent'));

beforeEach(() => {
  mocks.create.mockReset();
});

describe('решение по листу', () => {
  it('одна главная кнопка; куда ведёт переход - в подсказке', () => {
    const { onApprove } = mount();
    expect(button('Принять и дальше')).toHaveAttribute('title', 'Дальше: лист 7');
    expect(primary()).toHaveLength(1);
    fireEvent.click(button('Принять и дальше'));
    expect(onApprove).toHaveBeenCalledTimes(1);
  });

  it('на листе несколько видов: принимается показанный вид, а не лист', () => {
    mount({}, { bar: { views: [1, 2] } });
    expect(button('Принять вид и дальше')).toBeEnabled();
    expect(screen.queryByRole('button', { name: /Принять лист/ })).toBeNull();
  });

  it('непроверенных больше нет: на кнопке только принятие', () => {
    mount({ nextLabel: null });
    expect(button('Принять лист')).toBeEnabled();
  });

  it('контуры ещё грузятся: принять нельзя', () => {
    mount({}, { bar: { loading: true, geometryShown: false } });
    expect(button('Принять и дальше')).toBeDisabled();
    expect(screen.queryByRole('note')).toBeNull();
  });

  it('контуры на листе не показаны: принять нельзя, причина названа', () => {
    mount({}, { bar: { geometryShown: false } });
    expect(button('Принять и дальше')).toBeDisabled();
    expect(screen.getByRole('note')).toHaveTextContent('Построенный чертёж не показан');
  });

  it('второй щелчок двойного нажатия не срабатывает: он пришёлся бы на следующий лист', () => {
    const { onApprove } = mount();
    fireEvent.click(button('Принять и дальше'), { detail: 1 });
    fireEvent.click(button('Принять и дальше'), { detail: 2 });
    expect(onApprove).toHaveBeenCalledTimes(1);
  });

  it('открытые замечания: причина видна, замечания открываются отсюда', () => {
    const { onOpenRemarks } = mount({ block: 'Есть открытые замечания (2)', hasOpenRemarks: true });
    expect(button('Принять и дальше')).toBeDisabled();
    expect(screen.getByRole('note')).toHaveTextContent('Есть открытые замечания (2)');
    fireEvent.click(button('Открыть замечания'));
    expect(onOpenRemarks).toHaveBeenCalledTimes(1);
  });

  it('принятый лист: главной кнопки нет, тихо предложен следующий', () => {
    const { onNext, onApprove } = mount({ reviewed: true });
    expect(primary()).toHaveLength(0);
    fireEvent.click(button('Следующий лист'));
    expect(onNext).toHaveBeenCalledTimes(1);
    expect(onApprove).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /Принять/ })).toBeNull();
  });

  it('непроверенных нет, но документ не кончился: «Следующий лист» листает дальше', () => {
    const onNextPage = vi.fn();
    mount({ reviewed: true, nextLabel: null }, { onNextPage });
    expect(button('Следующий лист')).toHaveAttribute('title', 'Непроверенных листов нет');
    fireEvent.click(button('Следующий лист'));
    expect(onNextPage).toHaveBeenCalledTimes(1);
  });

  it('пометка о принятом листе даёт вернуться; отказ сервера виден', () => {
    const { onBack } = mount({ justApproved: 'Лист 6', error: 'Не удалось' });
    expect(screen.getByRole('status')).toHaveTextContent('Лист 6: принят');
    fireEvent.click(button('Вернуться'));
    expect(onBack).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('alert')).toHaveTextContent('Не удалось');
  });

  it('роль без права: кнопки и причины нет, замечания открыть можно', () => {
    mount(
      { block: 'Есть открытые замечания (2)', hasOpenRemarks: true, closes: ['№1 · Край плиты'] },
      { canApprove: false },
    );
    expect(screen.queryByRole('button', { name: /Принять/ })).toBeNull();
    expect(screen.queryByRole('note')).toBeNull();
    expect(screen.queryByRole('group', { name: 'Приёмка закроет замечания' })).toBeNull();
    expect(button('Открыть замечания')).toBeEnabled();
  });

  it('после принятия фокус на блоке решения: кнопка на время запроса недоступна', () => {
    mount();
    button('Принять и дальше').focus();
    fireEvent.click(button('Принять и дальше'));
    expect(screen.getByRole('group', { name: 'Решение по листу' })).toHaveFocus();
  });

  it('приёмка перечисляет замечания, которые закроет, и предупреждает о томе', () => {
    mount({ closes: ['№1 · Край плиты', '№3 · Проём'], hint: 'Том не перестроить.' });
    const list = screen.getByRole('group', { name: 'Приёмка закроет замечания' });
    expect(list).toHaveTextContent('№1 · Край плиты');
    expect(list).toHaveTextContent('№3 · Проём');
    expect(screen.getByText('Том не перестроить.')).toBeVisible();
  });

  it('лист на доработке можно пропустить, не принимая', () => {
    const { onNext, onApprove } = mount({ canSkip: true, block: 'Сначала сверьте лист.' });
    fireEvent.click(button('Следующий лист'));
    expect(onNext).toHaveBeenCalledTimes(1);
    expect(onApprove).not.toHaveBeenCalled();
  });

  it('открыта правка или обмер: решения и причин нет', () => {
    mount({ error: 'Не удалось', closes: ['№1'] }, { shown: false });
    expect(screen.queryByRole('group', { name: 'Решение по листу' })).toBeNull();
    expect(screen.queryByTestId('sheet-notes')).toBeNull();
  });
});

describe('лист с ошибкой после построенного вида', () => {
  it.each([false, true])('принять можно, причина рядом и не главная; телефон: %s', (phone) => {
    const onProblem = vi.fn();
    const { onApprove } = mount({}, { group: 'failed', onProblem, phone });
    expect(primary()).toEqual([button('Принять и дальше')]);
    fireEvent.click(button('Что случилось'));
    expect(onProblem).toHaveBeenCalledWith(button('Что случилось'));
    fireEvent.click(button('Принять и дальше'));
    expect(onApprove).toHaveBeenCalledTimes(1);
  });

  it('открытые замечания: принять нельзя, обе причины доступны', () => {
    mount({ block: 'Есть открытые замечания (2)', hasOpenRemarks: true }, { group: 'failed' });
    expect(button('Принять и дальше')).toBeDisabled();
    expect(screen.getByRole('note')).toHaveTextContent('Есть открытые замечания (2)');
    expect(button('Что случилось')).toBeEnabled();
  });

  it('вид принят, упали трассы: дальше идти можно, причина не пропадает', () => {
    mount({ reviewed: true }, { group: 'failed' });
    expect(primary()).toHaveLength(0);
    expect(button('Следующий лист')).toBeEnabled();
    expect(button('Что случилось')).toBeEnabled();
  });

  it('роль без права: только «Что случилось»', () => {
    mount({}, { group: 'failed', canApprove: false });
    expect(screen.getAllByRole('button')).toEqual([button('Что случилось')]);
  });
});

describe('лист без решения', () => {
  const convert = {
    projectId: 'p1',
    revisionId: 'r1',
    sheetId: 's2',
    pageIndex: 2,
    onCalibrate: vi.fn(),
    onJobCreated: vi.fn(),
  };

  it('не посчитан: «Посчитать лист» запускает один этот лист, масштаб берёт сервер', () => {
    render(<DecisionBar approval={null} group="rest" convert={convert} />);
    fireEvent.click(button('Посчитать лист'));
    expect(mocks.create).toHaveBeenCalledTimes(1);
    expect(mocks.create.mock.calls[0]?.[0]).toEqual({ pages: [2], autoScale: true });
  });

  describe('контуры уже построены, конструкций нет', () => {
    const calculated = pipelineSheet({
      convert: stage({ job_id: 'old' }),
      views: [pipelineView({ walls: null, zones: null })],
      state: 'idle',
    });
    const ask = () => {
      const onJobCreated = vi.fn();
      render(
        <DecisionBar
          approval={null}
          group="rest"
          convert={{ ...convert, onJobCreated }}
          pipelineSheet={calculated}
        />,
      );
      fireEvent.click(button('Посчитать лист'));
      return { onJobCreated, dialog: within(screen.getByRole('dialog')) };
    };
    const answer = (job: object) => {
      const options = mocks.create.mock.calls[0]?.[1] as {
        onSuccess: (job: object) => void;
        onSettled: () => void;
      };
      act(() => {
        options.onSuccess(job);
        options.onSettled();
      });
    };

    it('сначала вопрос о повторной приёмке и о ручных параметрах; «Отмена» ничего не запускает', () => {
      const { dialog } = ask();
      expect(dialog.getByText(/Приёмку вида и трассы нужно будет сделать заново/)).toBeVisible();
      expect(dialog.getByText(/ручные параметры части конструкций могут сброситься/)).toBeVisible();
      fireEvent.click(dialog.getByRole('button', { name: 'Отмена' }));
      expect(mocks.create).not.toHaveBeenCalled();
    });

    it('согласие запускает один этот лист и открывает новое задание', () => {
      const { dialog, onJobCreated } = ask();
      fireEvent.click(dialog.getByRole('button', { name: 'Посчитать заново' }));
      expect(mocks.create).toHaveBeenCalledTimes(1);
      expect(mocks.create.mock.calls[0]?.[0]).toEqual({ pages: [2], autoScale: true });
      answer({ job_id: 'new', status: 'queued', requested_pages: [2] });
      expect(onJobCreated).toHaveBeenCalledWith('new', [2]);
    });

    it('сервер вернул прежнее задание: сказано, что считать нечего', () => {
      const { dialog, onJobCreated } = ask();
      fireEvent.click(dialog.getByRole('button', { name: 'Посчитать заново' }));
      answer({ job_id: 'old', status: 'succeeded', requested_pages: [2] });
      expect(onJobCreated).not.toHaveBeenCalled();
      expect(screen.getByText(/заново он не считался/)).toBeInTheDocument();
    });
  });

  it('листа ещё не считали: вопроса нет, расчёт идёт сразу', () => {
    render(
      <DecisionBar
        approval={null}
        group="rest"
        convert={convert}
        pipelineSheet={pipelineSheet({ convert: null, views: [], state: 'idle' })}
      />,
    );
    fireEvent.click(button('Посчитать лист'));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(mocks.create).toHaveBeenCalledTimes(1);
  });

  it('расчёт не начался: причина под строкой листа', () => {
    mocks.create.mockImplementation((_input, options: { onError: (error: unknown) => void }) =>
      options.onError(new Error('сеть')),
    );
    render(<DecisionBar approval={null} group="rest" convert={convert} />);
    fireEvent.click(button('Посчитать лист'));
    expect(screen.getByRole('alert')).not.toBeEmptyDOMElement();
  });

  it('ошибка: «Что случилось» открывает причину у этой кнопки', () => {
    const onProblem = vi.fn();
    render(<DecisionBar approval={null} group="failed" onProblem={onProblem} />);
    fireEvent.click(button('Что случилось'));
    expect(onProblem).toHaveBeenCalledWith(button('Что случилось'));
  });

  it('лист уже в расчётах: «Посчитать лист» главной кнопкой не предлагается', () => {
    render(<DecisionBar approval={null} group="rest" convert={convert} taken />);
    expect(screen.queryByRole('button', { name: 'Посчитать лист' })).toBeNull();
  });

  it('лист тома КР не посчитан: кнопки расчёта нет, сказано, где строят том', () => {
    render(<DecisionBar approval={null} group="rest" convert={convert} volumeOnly />);
    expect(screen.queryAllByRole('button')).toHaveLength(0);
    expect(screen.getByRole('note')).toHaveTextContent('Лист КР строится вместе со всем томом');
  });

  it('лист тома КР с ошибкой: «Что случилось» ведёт к заданию тома в панели', () => {
    const onProblem = vi.fn();
    const onOpenPanel = vi.fn();
    render(
      <DecisionBar
        approval={null}
        group="failed"
        volumeOnly
        onProblem={onProblem}
        onOpenPanel={onOpenPanel}
      />,
    );
    fireEvent.click(button('Что случилось'));
    expect(onOpenPanel).toHaveBeenCalledWith('job');
    expect(onProblem).not.toHaveBeenCalled();
  });

  it('контуры тома построены: приёмка как прежде, подсказки о томе нет', () => {
    mount({}, { volumeOnly: true });
    expect(button('Принять и дальше')).toBeEnabled();
    expect(screen.queryByRole('note')).toBeNull();
  });

  it('считается: кнопки нет', () => {
    render(<DecisionBar approval={null} group="running" />);
    expect(screen.queryAllByRole('button')).toHaveLength(0);
  });
});
