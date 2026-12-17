import { render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { SideNav } from './SideNav';

vi.mock('next/navigation', () => ({
  usePathname: () => '/projects',
}));

vi.mock('next/link', () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

vi.mock('@/components/shell/AccountMenu', () => ({
  AccountMenu: () => <div data-testid="account-menu" />,
}));

vi.mock('@/components/shell/BuildBadge', () => ({
  BuildBadge: () => <div data-testid="build-badge" />,
}));

vi.mock('@/lib/queries', () => ({
  useFeatures: () => ({
    'takeoff.manual': true,
    'models.gateway': false,
    reports: false,
  }),
}));

vi.mock('@/lib/session', () => ({
  useHasPermission: () => false,
}));

describe('SideNav', () => {
  it('оставляет «Шаблоны» неактивными без ссылки на /templates даже при takeoff.manual=true', () => {
    render(<SideNav />);

    const projectsLink = screen.getByRole('link', { name: 'Проекты' });
    expect(projectsLink).toHaveAttribute('href', '/projects');

    expect(screen.queryByRole('link', { name: /Шаблоны/ })).toBeNull();
    const templatesItem = screen.getByLabelText('Шаблоны — Этап 2');
    expect(templatesItem).toHaveAttribute('aria-disabled', 'true');
  });
});
