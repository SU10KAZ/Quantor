import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ProjectAgents } from './ProjectAgents';

const state = vi.hoisted(() => ({ enabled: true, permissions: ['project.read'] }));
vi.mock('@/components/shell/TopBar', () => ({ TopBar: () => null }));
vi.mock('@/lib/queries', () => ({
  useFeatures: () => ({ 'cad.export': state.enabled }),
  useMeta: () => ({ isSuccess: true }),
  useProject: () => ({ data: { name: 'Проект' } }),
}));
vi.mock('@/lib/session', () => ({
  useSession: () => ({ data: { permissions: state.permissions } }),
}));
vi.mock('./ProjectAiStages', () => ({
  ProjectAiStages: ({ canRun }: { canRun: boolean }) => <p>{canRun ? 'Запуск' : 'Просмотр'}</p>,
}));

describe('Агенты и настройки', () => {
  beforeEach(() => {
    state.enabled = true;
    state.permissions = ['project.read'];
  });

  it('показывает путь в обзор и скрывает настройки администратора', () => {
    render(<ProjectAgents projectId="p-1" />);
    expect(screen.getByRole('link', { name: 'Обзор' })).toHaveAttribute('href', '/projects/p-1');
    expect(screen.getByText('Просмотр')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Промпты ИИ' })).not.toBeInTheDocument();
  });

  it('разделяет право запуска и управление промптами', () => {
    state.permissions.push('system.admin');
    render(<ProjectAgents projectId="p-1" />);
    expect(screen.getByRole('link', { name: 'Промпты ИИ' })).toHaveAttribute('href', '/ai-prompts');
    expect(screen.getByText('Просмотр')).toBeInTheDocument();
  });

  it('открывает запуск инженеру, не раскрывая управление версиями', () => {
    state.permissions.push('document.upload');
    render(<ProjectAgents projectId="p-1" />);
    expect(screen.getByText('Запуск')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Промпты ИИ' })).not.toBeInTheDocument();
  });

  it.each([
    [false, true],
    [true, false],
  ])('не запрашивает этапы без CAD или доступа к проекту %s %s', (enabled, read) => {
    state.enabled = enabled;
    if (!read) state.permissions = [];
    render(<ProjectAgents projectId="p-1" />);
    expect(screen.getByText('Проверка чертежей недоступна')).toBeInTheDocument();
    expect(screen.queryByText('Просмотр')).not.toBeInTheDocument();
  });
});
