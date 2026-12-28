import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { CadViewTitle } from './CadViewTitle';
import { diagnostics } from './fixtures';

describe('CadViewTitle', () => {
  it('принятый человеком вид подписан «Вид принят» вместо итога движка', () => {
    const { rerender } = render(<CadViewTitle diagnostics={diagnostics()} />);
    expect(screen.queryByText('Вид принят')).toBeNull();
    rerender(<CadViewTitle diagnostics={diagnostics()} approved />);
    expect(screen.getByText('Вид принят')).toBeInTheDocument();
    expect(screen.queryByText(/нужна проверка/)).toBeNull();
    expect(screen.getByRole('heading', { name: /Стр\. 1 · вид 1/ })).toBeInTheDocument();
  });
});
