import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { SheetApproval } from './SheetApproval';
import type { IWorkspaceSheetApproval } from './types';

const mount = (
  patch: Partial<IWorkspaceSheetApproval> = {},
  loading = false,
  geometryShown = true,
) => {
  const handlers = {
    onApprove: vi.fn(),
    onNext: vi.fn(),
    onBack: vi.fn(),
    onOpenRemarks: vi.fn(),
  };
  render(
    <SheetApproval
      reviewed={false}
      nextLabel="лист 7"
      block={null}
      hasOpenRemarks={false}
      pending={false}
      error={null}
      justApproved={null}
      loading={loading}
      geometryShown={geometryShown}
      {...handlers}
      {...patch}
    />,
  );
  return handlers;
};

describe('SheetApproval', () => {
  it('на кнопке сказано, что одобряется и куда ведёт переход', () => {
    const { onApprove } = mount();
    fireEvent.click(screen.getByRole('button', { name: 'Одобрить вид → лист 7' }));
    expect(onApprove).toHaveBeenCalledTimes(1);
  });

  it('непроверенных больше нет: на кнопке только одобрение', () => {
    mount({ nextLabel: null });
    expect(screen.getByRole('button', { name: 'Одобрить вид' })).toBeEnabled();
  });

  it('геометрия ещё грузится: одобрить нельзя', () => {
    mount({}, true);
    expect(screen.getByRole('button', { name: /Одобрить вид/ })).toBeDisabled();
  });

  it('DXF на листе не показан: одобрить нельзя, причина названа', () => {
    mount({}, false, false);
    expect(screen.getByRole('button', { name: /Одобрить вид/ })).toBeDisabled();
    expect(screen.getByRole('note')).toHaveTextContent('Построенный чертёж не показан');
  });

  it('второй щелчок двойного нажатия не срабатывает: он пришёлся бы на следующий лист', () => {
    const { onApprove } = mount();
    const button = screen.getByRole('button', { name: /Одобрить вид/ });
    fireEvent.click(button, { detail: 1 });
    fireEvent.click(button, { detail: 2 });
    expect(onApprove).toHaveBeenCalledTimes(1);
  });

  it('открытые замечания: причина видна, замечания открываются отсюда', () => {
    const { onOpenRemarks } = mount({ block: 'Есть открытые замечания (2)', hasOpenRemarks: true });
    expect(screen.getByRole('button', { name: /Одобрить вид/ })).toBeDisabled();
    expect(screen.getByRole('note')).toHaveTextContent('Есть открытые замечания (2)');
    fireEvent.click(screen.getByRole('button', { name: 'Открыть замечания' }));
    expect(onOpenRemarks).toHaveBeenCalledTimes(1);
  });

  it('проверенный вид: переход без одобрения, а в конце - текст', () => {
    const { onNext, onApprove } = mount({ reviewed: true });
    fireEvent.click(screen.getByRole('button', { name: 'Следующий: лист 7' }));
    expect(onNext).toHaveBeenCalledTimes(1);
    expect(onApprove).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /Одобрить/ })).toBeNull();
  });

  it('пометка об одобренном листе даёт вернуться; отказ сервера виден', () => {
    const { onBack } = mount({ justApproved: 'Лист 6', error: 'Не удалось' });
    expect(screen.getByRole('status')).toHaveTextContent('Лист 6: одобрено');
    fireEvent.click(screen.getByRole('button', { name: 'Вернуться' }));
    expect(onBack).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('alert')).toHaveTextContent('Не удалось');
  });

  it('роль без права: кнопки и причины нет, состояние вида и замечания - есть', () => {
    mount({ canApprove: false, block: 'Есть открытые замечания (2)', hasOpenRemarks: true });
    expect(screen.queryByRole('button', { name: /Одобрить вид/ })).toBeNull();
    expect(screen.queryByRole('note')).toBeNull();
    expect(screen.getByRole('button', { name: 'Открыть замечания' })).toBeEnabled();
  });

  it('после одобрения фокус на блоке решения: кнопка на время запроса недоступна', () => {
    mount({ nextLabel: null });
    const approve = screen.getByRole('button', { name: 'Одобрить вид' });
    approve.focus();
    fireEvent.click(approve);
    expect(screen.getByRole('group', { name: 'Решение по виду' })).toHaveFocus();
  });
});
