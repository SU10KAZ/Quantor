import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  mutate: vi.fn(),
  calibration: { current: 'calibrated' as string },
  features: { current: { 'takeoff.manual': true } as Record<string, boolean> },
  states: vi.fn(),
}));

vi.mock('@/lib/queries', () => ({ useFeatures: () => mocks.features.current }));
vi.mock('@/lib/cad/sheet-queries', () => ({
  useSheetCalibrationStates: (sheets: readonly { page_index: number }[], enabled: boolean) => {
    mocks.states(sheets, enabled);
    return new Map(sheets.map((sheet) => [sheet.page_index, mocks.calibration.current]));
  },
}));
vi.mock('@/lib/cad/queries', () => ({
  useCreateCadJob: () => ({ mutate: mocks.mutate, isPending: false }),
}));

import { useWorkspaceStore } from '@/store/workspace';

import { WorkspaceCadConvert } from './WorkspaceCadConvert';

const onCalibrate = vi.fn();

const mount = (onJobCreated = vi.fn()) => {
  render(
    <WorkspaceCadConvert
      projectId="p"
      revisionId="r"
      sheetId="s3"
      pageIndex={3}
      onCalibrate={onCalibrate}
      onJobCreated={onJobCreated}
    />,
  );
  return onJobCreated;
};

const button = () => screen.getByRole('button', { name: 'Посчитать лист' });

beforeEach(() => {
  vi.clearAllMocks();
  mocks.calibration.current = 'calibrated';
  mocks.features.current = { 'takeoff.manual': true };
  useWorkspaceStore.setState({ tool: 'pointer' });
});

describe('WorkspaceCadConvert', () => {
  it('создаёт задание на одну страницу листа и сообщает о нём', () => {
    const onJobCreated = mount();
    fireEvent.click(button());
    expect(mocks.mutate).toHaveBeenCalledTimes(1);
    expect(mocks.mutate.mock.calls[0]?.[0]).toEqual({ pages: [3], autoScale: true });
    const options = mocks.mutate.mock.calls[0]?.[1] as { onSuccess: (job: unknown) => void };
    act(() => options.onSuccess({ job_id: 'new', requested_pages: [3] }));
    expect(onJobCreated).toHaveBeenCalledWith('new', [3]);
  });

  it('неповторяемый отказ: показана причина, задание не открывается', () => {
    const onJobCreated = mount();
    fireEvent.click(button());
    const options = mocks.mutate.mock.calls[0]?.[1] as { onSuccess: (job: unknown) => void };
    act(() =>
      options.onSuccess({
        job_id: 'old',
        status: 'failed',
        retryable: false,
        retry_blocked_reason: 'Движок детерминирован.',
      }),
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Движок детерминирован.');
    expect(onJobCreated).not.toHaveBeenCalled();
  });

  it('калибровка читается только у этого листа', () => {
    mount();
    const [sheets, enabled] = mocks.states.mock.calls.at(-1) as [
      { id: string; page_index: number }[],
      boolean,
    ];
    expect(sheets).toEqual([{ id: 's3', page_index: 3 }]);
    expect(enabled).toBe(true);
  });

  it('нет калибровки: метка, подсказка про движок и «Откалибровать»; запуск открыт с автомасштабом', () => {
    mocks.calibration.current = 'missing';
    mount();
    expect(screen.getByText('Нет калибровки')).toBeInTheDocument();
    expect(
      screen.getByText(
        'Масштаб определится по размерам чертежа; если не подтвердится — откалибруйте вручную.',
      ),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Откалибровать' }));
    expect(onCalibrate).toHaveBeenCalledTimes(1);
    expect(button()).toBeEnabled();
    fireEvent.click(button());
    expect(mocks.mutate).toHaveBeenCalledTimes(1);
    expect(mocks.mutate.mock.calls[0]?.[0]).toEqual({ pages: [3], autoScale: true });
  });

  it('инструмент «Масштаб» включён: вместо кнопки подсказка', () => {
    mocks.calibration.current = 'missing';
    useWorkspaceStore.setState({ tool: 'scale' });
    mount();
    expect(screen.queryByRole('button', { name: 'Откалибровать' })).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent(
      'Щёлкните две точки на листе с известным расстоянием',
    );
  });

  it('флаг ручного обмера выключен: вместо кнопки - пояснение', () => {
    mocks.features.current = {};
    mocks.calibration.current = 'missing';
    mount();
    expect(screen.queryByRole('button', { name: 'Откалибровать' })).toBeNull();
    expect(
      screen.getByText(/Калибровка недоступна: включите в пространстве флаг/),
    ).toBeInTheDocument();
  });

  it('калибровка проверяется - запуск закрыт; статус не прочитан - решает сервер', () => {
    mocks.calibration.current = 'loading';
    const { unmount } = render(
      <WorkspaceCadConvert
        projectId="p"
        revisionId="r"
        sheetId="s3"
        pageIndex={3}
        onCalibrate={onCalibrate}
        onJobCreated={vi.fn()}
      />,
    );
    expect(button()).toBeDisabled();
    unmount();

    mocks.calibration.current = 'unknown';
    mount();
    expect(button()).toBeEnabled();
  });

  it('ответ 409 по этой странице: метка, кнопка «Откалибровать», запуск не закрыт', () => {
    mocks.calibration.current = 'unknown';
    mount();
    fireEvent.click(button());
    const options = mocks.mutate.mock.calls[0]?.[1] as { onError: (error: unknown) => void };
    act(() => {
      options.onError({ detail: { code: 'CAD_CALIBRATION_REQUIRED', issue: { pages: '3' } } });
    });
    expect(screen.getByRole('alert')).toHaveTextContent('стр. 4');
    expect(screen.getByText('Нет калибровки')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Откалибровать' })).toBeInTheDocument();
    expect(button()).toBeEnabled();
  });

  it('иной отказ: текст ошибки, запуск остаётся доступным', () => {
    mocks.calibration.current = 'unknown';
    mount();
    fireEvent.click(button());
    const options = mocks.mutate.mock.calls[0]?.[1] as { onError: (error: unknown) => void };
    act(() => options.onError({ detail: { code: 'CAD_OTHER' } }));
    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(screen.queryByText('Нет калибровки')).toBeNull();
    expect(button()).toBeEnabled();
  });

  describe('режим «заново»', () => {
    const mountAgain = (onJobCreated = vi.fn()) => {
      render(
        <WorkspaceCadConvert
          projectId="p"
          revisionId="r"
          sheetId="s3"
          pageIndex={3}
          onCalibrate={onCalibrate}
          onJobCreated={onJobCreated}
          again
          currentJobId="old"
        />,
      );
      return onJobCreated;
    };
    const againButton = () => screen.getByRole('button', { name: 'Посчитать заново' });
    const confirm = () => {
      fireEvent.click(againButton());
      const dialog = screen.getByRole('dialog');
      expect(dialog).toHaveTextContent('Посчитать лист заново?');
      expect(dialog).toHaveTextContent('Приёмку вида и трассы нужно будет сделать заново');
      fireEvent.click(within(dialog).getByRole('button', { name: 'Посчитать заново' }));
    };
    const succeed = (job: unknown) => {
      const options = mocks.mutate.mock.calls[0]?.[1] as { onSuccess: (job: unknown) => void };
      act(() => options.onSuccess(job));
    };

    it('вместо основной кнопки - «Посчитать заново», запроса до подтверждения нет', () => {
      mountAgain();
      expect(screen.queryByRole('button', { name: 'Посчитать лист' })).toBeNull();
      fireEvent.click(againButton());
      expect(mocks.mutate).not.toHaveBeenCalled();
    });

    it('подтверждение создаёт задание; новое задание открывается', () => {
      const onJobCreated = mountAgain();
      confirm();
      expect(mocks.mutate).toHaveBeenCalledTimes(1);
      expect(mocks.mutate.mock.calls[0]?.[0]).toEqual({ pages: [3], autoScale: true });
      succeed({ job_id: 'new', requested_pages: [3] });
      expect(onJobCreated).toHaveBeenCalledWith('new', [3]);
      expect(screen.queryByText(/Уже актуально/)).toBeNull();
    });

    it('сервер вернул то же задание: onJobCreated не вызван, сказано «Уже актуально»', () => {
      const onJobCreated = mountAgain();
      confirm();
      succeed({ job_id: 'old', requested_pages: [3] });
      expect(onJobCreated).not.toHaveBeenCalled();
      const status = screen.getByRole('status');
      expect(status).toHaveTextContent('Уже актуально');
      expect(status).toHaveTextContent('заново он не считался');
      expect(status).toHaveTextContent('кнопкой «Повторить» у шага');
    });

    it('«Отмена» не создаёт задание', () => {
      mountAgain();
      fireEvent.click(againButton());
      fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Отмена' }));
      expect(mocks.mutate).not.toHaveBeenCalled();
    });

    it('нет калибровки: кнопка открыта (автомасштаб), метка видна', () => {
      mocks.calibration.current = 'missing';
      mountAgain();
      expect(againButton()).toBeEnabled();
      expect(screen.getByText('Нет калибровки')).toBeInTheDocument();
    });
  });
});

describe('WorkspaceCadConvert: роль без права на правку', () => {
  const show = (again: boolean) =>
    render(
      <WorkspaceCadConvert
        projectId="p"
        revisionId="r"
        sheetId="s3"
        pageIndex={3}
        onCalibrate={onCalibrate}
        onJobCreated={vi.fn()}
        again={again}
        canEdit={false}
      />,
    );

  it.each([false, true])('кнопки преобразования нет (повторный запуск: %s)', (again) => {
    show(again);
    expect(screen.queryByRole('button', { name: /Посчитать/ })).toBeNull();
  });
});
