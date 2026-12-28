import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { TopBar } from './TopBar';

const mocks = vi.hoisted(() => ({
  features: {} as Record<string, boolean>,
  permissions: [] as string[],
}));

vi.mock('@/lib/queries', () => ({ useFeatures: () => mocks.features }));
vi.mock('@/lib/session', () => ({
  useHasPermission: (permission: string) => mocks.permissions.includes(permission),
}));
vi.mock('@/components/projects/ProjectSections', () => ({
  ProjectSections: ({ current }: { current?: string }) => (
    <nav aria-label="Разделы проекта">{current ?? 'нет'}</nav>
  ),
}));
vi.mock('./AccountMenu', () => ({
  AccountMenu: () => <button type="button">Учётная запись</button>,
}));

const PROJECT = { id: 'p1', name: 'Северный квартал' };
const headings = () => screen.getAllByRole('heading', { level: 1 }).map((node) => node.textContent);

beforeEach(() => {
  mocks.features = {};
  mocks.permissions = [];
});

describe('шапка в проекте', () => {
  it('раздел: знак к проектам, имя к обзору, один скрытый заголовок', () => {
    render(<TopBar project={PROJECT} section="building" />);
    expect(screen.getByRole('link', { name: 'Quantor — к списку проектов' })).toHaveAttribute(
      'href',
      '/projects',
    );
    expect(screen.getByRole('link', { name: 'Северный квартал' })).toHaveAttribute(
      'href',
      '/projects/p1',
    );
    expect(headings()).toEqual(['Здание']);
    expect(screen.getByRole('heading', { level: 1 })).toHaveClass('visually-hidden');
    expect(screen.getByRole('button', { name: 'Учётная запись' })).toBeInTheDocument();
  });

  it('раздел IFC: заголовок «Проверка IFC», раздел передан полосе', () => {
    render(<TopBar project={PROJECT} section="ifc" />);
    expect(headings()).toEqual(['Проверка IFC']);
    expect(screen.getByRole('navigation', { name: 'Разделы проекта' })).toHaveTextContent('ifc');
  });

  it('у страницы свой h1 - шапка второго не ставит', () => {
    render(<TopBar project={PROJECT} section="sheets" ownHeading />);
    expect(screen.queryByRole('heading')).toBeNull();
  });

  it('«Ещё» пустое - кнопки нет', () => {
    render(<TopBar project={PROJECT} section="summary" />);
    expect(screen.queryByRole('button', { name: 'Ещё' })).toBeNull();
  });

  it('страница из «Ещё»: заголовок виден, пункт меню отмечен', () => {
    mocks.features = { 'project.consistency': true, 'tender.versions': true };
    render(<TopBar project={PROJECT} title="Версии тендера" status="пилот" />);
    expect(headings()).toEqual(['Версии тендера']);
    expect(screen.getByRole('heading', { level: 1 })).not.toHaveClass('visually-hidden');
    expect(screen.getByText('пилот')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Ещё' }));
    const items = within(screen.getByRole('menu', { name: 'Ещё' })).getAllByRole('menuitem');
    expect(items.map((item) => [item.textContent, item.getAttribute('aria-current')])).toEqual([
      ['Этажи и корпуса', null],
      ['Сведения о листах', null],
      ['Вопросы к документации', null],
      ['Версии тендера', 'page'],
    ]);
  });
});

describe('шапка вне проекта', () => {
  it('заголовок виден, есть возврат; разделов проекта и «Ещё» нет', () => {
    mocks.features = { 'project.consistency': true };
    render(
      <TopBar
        title="Настройки"
        back={{ label: 'Проекты', href: '/projects' }}
        actions="действие"
      />,
    );
    expect(headings()).toEqual(['Настройки']);
    expect(screen.getByRole('link', { name: 'Проекты' })).toHaveAttribute('href', '/projects');
    expect(screen.getAllByText('действие')).toHaveLength(1);
    expect(screen.queryByRole('navigation')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Ещё' })).toBeNull();
  });
});
