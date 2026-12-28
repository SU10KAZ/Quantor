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

import { CadDraftsContext, type CadDrafts } from '@/components/workspace/cad/cad-drafts';

import { RoofTemplateEditor } from './RoofTemplateEditor';
import { roofTemplate } from './roof-fixtures';

const renderEditor = (template: ReturnType<typeof roofTemplate> | null = null) => {
  const onClose = vi.fn();
  const drafts: CadDrafts = new Map();
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <CadDraftsContext value={drafts}>
        <RoofTemplateEditor projectId="p1" template={template} onClose={onClose} />
      </CadDraftsContext>
    </QueryClientProvider>,
  );
  return { onClose, drafts };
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

  it('несохранённый ввод отмечен черновиком листа, возврат к исходному его снимает', () => {
    const { drafts } = renderEditor(roofTemplate({ name: 'Плоская' }));
    expect(drafts.size).toBe(0);
    typeInto('Название состава', 'Другая');
    expect([...drafts.values()]).toEqual(['состав кровли']);
    typeInto('Название состава', 'Плоская');
    expect(drafts.size).toBe(0);
  });

  it('слои добавляются, переставляются и удаляются; число с запятой уходит числом', async () => {
    const { onClose } = renderEditor();
    typeInto('Название состава', ' Плоская ');
    typeInto('Работа: слой 1', 'Стяжка');
    typeInto('Толщина, мм: слой 1', '12,5');
    typeInto('Завод на стены и парапет, мм: слой 1', '300');
    click('Добавить слой');
    typeInto('Работа: слой 2', 'Утепление');
    typeInto('Материал: слой 2', 'XPS');
    fireEvent.click(screen.getByRole('checkbox', { name: 'По уклону: слой 2' }));
    // У слоя по уклону - наименьшая толщина и предел, числа слоёв и завода нет.
    expect(screen.queryByRole('textbox', { name: 'Число слоёв: слой 2' })).toBeNull();
    expect(screen.queryByRole('textbox', { name: /Завод.*слой 2/ })).toBeNull();
    typeInto('Наименьшая толщина, мм: слой 2', '50');
    typeInto('Предел толщины, мм: слой 2', '200');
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
          {
            work: 'Утепление',
            material: 'XPS',
            thickness_mm: 50,
            coats: 1,
            by_slope: true,
            thickness_max_mm: 200,
            upstand_mm: null,
          },
          {
            work: 'Стяжка',
            material: null,
            thickness_mm: 12.5,
            coats: 1,
            by_slope: false,
            thickness_max_mm: null,
            upstand_mm: 300,
          },
        ],
      },
    });
  });

  it('второй слой по уклону: замечание сразу, запрос не уходит', () => {
    renderEditor();
    typeInto('Название состава', 'А');
    typeInto('Работа: слой 1', 'Разуклонка');
    click('Добавить слой');
    typeInto('Работа: слой 2', 'Керамзит');
    fireEvent.click(screen.getByRole('checkbox', { name: 'По уклону: слой 1' }));
    expect(screen.queryByText(/может быть только один/)).toBeNull();
    fireEvent.click(screen.getByRole('checkbox', { name: 'По уклону: слой 2' }));
    expect(screen.getByText(/может быть только один/)).toBeInTheDocument();
    click('Создать состав');
    expect(api.createCadRoofTemplate).not.toHaveBeenCalled();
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
