import { fireEvent, render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { expect, it, vi } from 'vitest';

import { SheetRevoke } from './SheetRevoke';

vi.mock('@/components/cad/mep/CadMepRevoke', () => ({
  CadMepRevoke: ({ decision, label }: { decision: { id: string }; label: string }) => (
    <button type="button">{`${label}: ${decision.id}`}</button>
  ),
}));

type Props = ComponentProps<typeof SheetRevoke>;
const mount = (mask: object | null, mep: object | null) =>
  render(<SheetRevoke mask={mask as Props['mask']} mep={mep as Props['mep']} />);
const sheet = { revision_id: 'r1', page_index: 4 };
const button = () => screen.getByRole('button', { name: /^Вернуть на проверку/ });

it('лист КР возвращается на проверку; пока сохраняется - нельзя', () => {
  const onSetStatus = vi.fn();
  const { unmount } = mount({ sheet, updating: false, onSetStatus }, null);
  fireEvent.click(button());
  expect(onSetStatus).toHaveBeenCalledExactlyOnceWith('needs_review');
  unmount();

  mount({ sheet, updating: true, onSetStatus }, null);
  expect(button()).toBeDisabled();
});

it('отказ сервера виден у кнопки; чужой отказ и отказ другого листа - нет', () => {
  const at = (page: number) => (
    <SheetRevoke
      mask={
        {
          sheet: { ...sheet, page_index: page },
          updating: false,
          updateError: 'Лист изменили в другой вкладке',
          onSetStatus: vi.fn(),
        } as unknown as Props['mask']
      }
      mep={null}
    />
  );
  const { rerender } = render(at(4));
  expect(screen.queryByRole('alert')).toBeNull();
  fireEvent.click(button());
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Не удалось вернуть лист: Лист изменили в другой вкладке',
  );
  expect(screen.getByRole('alert')).toHaveClass('text-danger');
  rerender(at(5));
  expect(screen.queryByRole('alert')).toBeNull();
});

it('лист АР отзывает свою приёмку; при принятых трассах - нельзя, причина в подсказке', () => {
  const approval = { id: 'a1' };
  const { unmount } = mount(null, { approval, routeJobs: [], parent: {} });
  expect(button()).toHaveTextContent('a1');
  unmount();

  mount(null, { approval, routeJobs: [{ accepted: true, approval_id: 'a1' }], parent: {} });
  expect(button()).toBeDisabled();
  expect(button()).toHaveAttribute('title', expect.stringMatching(/трасс/));
});

it('записи о приёмке нет - кнопки нет', () => {
  const { container } = mount(null, { approval: null, routeJobs: [], parent: {} });
  expect(container).toBeEmptyDOMElement();
});
