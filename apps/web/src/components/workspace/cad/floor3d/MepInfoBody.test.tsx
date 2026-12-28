import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { MepInfoBody } from './MepInfoBody';

afterEach(cleanup);

describe('тело карточки объекта', () => {
  it('длинный список свёрнут: 12 позиций и «ещё N»; предупреждение - текстом', () => {
    const items = Array.from({ length: 15 }, (_, i) => `кабель ${i + 1}`);
    render(
      <MepInfoBody
        info={{
          title: 'Лоток',
          rows: [],
          sections: [{ title: 'Внутри', rows: [], items, warning: 'Предел превышен' }],
        }}
      />,
    );
    expect(screen.getAllByRole('listitem')).toHaveLength(12);
    expect(screen.getByText('Предел превышен')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'ещё 3' }));
    expect(screen.getAllByRole('listitem')).toHaveLength(15);
  });
});
