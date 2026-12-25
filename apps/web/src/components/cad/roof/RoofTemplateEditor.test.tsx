import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
  createCadRoofTemplate: vi.fn(),
  updateCadRoofTemplate: vi.fn(),
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...api,
}));

import { RoofTemplateEditor } from './RoofTemplateEditor';
import { roofTemplate } from './roof-fixtures';

const renderEditor = (template: ReturnType<typeof roofTemplate> | null = null) => {
  const onClose = vi.fn();
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RoofTemplateEditor projectId="p1" template={template} onClose={onClose} />
    </QueryClientProvider>,
  );
  return { onClose };
};

const typeInto = (name: string, value: string) =>
  fireEvent.change(screen.getByRole('textbox', { name }), { target: { value } });
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));

describe('редактор состава кровли', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.createCadRoofTemplate.mockResolvedValue({ data: roofTemplate() });
    api.updateCadRoofTemplate.mockResolvedValue({ data: roofTemplate() });
  });

  it('новый состав: поля пустые, без названия и работы запрос не уходит', () => {
    renderEditor();
    expect(screen.getByRole('textbox', { name: 'Толщина, мм: слой 1' })).toHaveValue('');
    typeInto('Толщина, мм: слой 1', '1200');
    typeInto('Число слоёв: слой 1', '9');
    click('Создать состав');
    expect(screen.getByText('Укажите название состава')).toBeInTheDocument();
    expect(screen.getByText('Укажите работу')).toBeInTheDocument();
    expect(screen.getByText('Толщина: больше 0 и не более 1000 мм')).toBeInTheDocument();
    expect(screen.getByText('Число слоёв: целое от 1 до 5')).toBeInTheDocument();
    expect(api.createCadRoofTemplate).not.toHaveBeenCalled();
  });

  it('слои добавляются, переставляются и удаляются; число с запятой уходит числом', async () => {
    const { onClose } = renderEditor();
    typeInto('Название состава', ' Плоская ');
    typeInto('Работа: слой 1', 'Стяжка');
    typeInto('Толщина, мм: слой 1', '12,5');
    click('Добавить слой');
    typeInto('Работа: слой 2', 'Утепление');
    typeInto('Материал: слой 2', 'XPS');
    fireEvent.click(screen.getByRole('checkbox', { name: 'По уклону: слой 2' }));
    click('Выше: слой 2');
    click('Добавить слой');
    click('Удалить слой 3');
    click('Создать состав');
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(api.createCadRoofTemplate).toHaveBeenCalledWith({
      throwOnError: true,
      path: { project_id: 'p1' },
      body: {
        name: 'Плоская',
        layers: [
          { work: 'Утепление', material: 'XPS', thickness_mm: null, coats: 1, by_slope: true },
          { work: 'Стяжка', material: null, thickness_mm: 12.5, coats: 1, by_slope: false },
        ],
      },
    });
  });

  it('правка шлёт PATCH; 409 - у поля названия', async () => {
    api.updateCadRoofTemplate.mockRejectedValue({
      detail: { code: 'CAD_ROOF_TEMPLATE_NAME_TAKEN' },
    });
    const { onClose } = renderEditor(roofTemplate());
    click('Сохранить');
    expect(
      await screen.findByText('Состав кровли с таким названием уже есть в проекте.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Название состава' })).toHaveAttribute(
      'aria-invalid',
      'true',
    );
    expect(api.updateCadRoofTemplate.mock.lastCall?.[0].path).toEqual({
      project_id: 'p1',
      template_id: 't1',
    });
    expect(onClose).not.toHaveBeenCalled();
  });
});
