import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { projectSections } from '@/lib/project-sections';

import { BottomNav } from './BottomNav';

const mocks = vi.hoisted(() => ({ pathname: '/projects', admin: false, ifc: false }));

vi.mock('next/navigation', () => ({ usePathname: () => mocks.pathname }));
vi.mock('@/lib/session', () => ({ useHasPermission: () => mocks.admin }));
vi.mock('@/components/projects/useProjectSections', () => ({
  useProjectSections: (projectId: string) => ({
    sections: projectSections(
      projectId,
      { 'cad.export': true, 'cad.ifc_export': mocks.ifc },
      '/sheet',
    ),
    remarks: 7,
  }),
}));

const links = (name: string) =>
  within(screen.getByRole('navigation', { name }))
    .getAllByRole('link')
    .map((link) => [link.textContent, link.getAttribute('aria-current')]);

beforeEach(() => {
  mocks.pathname = '/projects';
  mocks.admin = false;
  mocks.ifc = false;
});

describe('нижняя полоса', () => {
  it('вне проекта - страницы портала, «Очередь» только по праву', () => {
    const { unmount } = render(<BottomNav />);
    expect(links('Разделы портала')).toEqual([
      ['Проекты', 'page'],
      ['Настройки', null],
    ]);
    unmount();
    mocks.admin = true;
    mocks.pathname = '/queue';
    render(<BottomNav />);
    expect(links('Разделы портала')).toEqual([
      ['Проекты', null],
      ['Очередь', 'page'],
      ['Настройки', null],
    ]);
  });

  it('в проекте - пять разделов, открытый отмечен, у замечаний число', () => {
    mocks.pathname = '/projects/p1/vor';
    render(<BottomNav />);
    expect(links('Разделы проекта')).toEqual([
      ['Обзор', null],
      ['Листы', null],
      ['Здание', null],
      ['Объёмы', 'page'],
      ['Замечания7', null],
    ]);
    expect(screen.queryByRole('navigation', { name: 'Разделы портала' })).toBeNull();
  });

  it('страница IFC: подпись короткая, имя полное, пункт отмечен', () => {
    mocks.ifc = true;
    mocks.pathname = '/projects/p1/ifc';
    render(<BottomNav />);
    const link = screen.getByRole('link', { name: 'Проверка IFC' });
    expect(link).toHaveTextContent('IFC');
    expect(link).toHaveAttribute('href', '/projects/p1/ifc?check=1');
    expect(link).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('link', { name: 'Обзор' })).not.toHaveAttribute('aria-current');
  });

  it('на рабочей области листа полосы нет: низ занят её кнопками', () => {
    mocks.pathname = '/projects/p1/workspace';
    render(<BottomNav />);
    expect(screen.queryByRole('navigation')).toBeNull();
  });
});
