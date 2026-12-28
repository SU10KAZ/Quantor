import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { DEFAULT_LOOK } from '@/components/viewer/DrawingViewport';

import { sheetMenuItems } from './sheet-menu-items';
import { SheetMenu, type ISheetLookControl } from './SheetMenu';

type Input = Parameters<typeof sheetMenuItems>[0];

const input = (patch: Partial<Input> = {}): Input => ({
  phone: false,
  processing: { note: 'Нужно: принять лист', onOpen: vi.fn() },
  onDetails: vi.fn(),
  recognition: { on: false, note: '12 блоков', onToggle: vi.fn() },
  onFiles: vi.fn(),
  remark: { label: 'Замечание', onClick: vi.fn() },
  measuring: { label: 'Обмеры', onStart: vi.fn() },
  beside: { on: false, onToggle: vi.fn() },
  onFit: vi.fn(),
  onFitWidth: vi.fn(),
  pan: { on: false, onToggle: vi.fn() },
  ...patch,
});
const labels = (patch: Partial<Input> = {}) => {
  const { items, view } = sheetMenuItems(input(patch));
  return [items.map((item) => item.label), view.map((item) => item.label)];
};

describe('пункты меню листа', () => {
  it('широкий экран: то, что не нужно каждый раз', () => {
    expect(labels()).toEqual([
      ['Обработка листа', 'Подробности листа', 'Файлы и DXF', 'Распознавание'],
      ['По ширине', 'Панорама'],
    ]);
  });

  it('телефон: сюда же ушли замечание, обмеры, «Рядом» и «Весь лист»', () => {
    expect(labels({ phone: true })).toEqual([
      [
        'Замечание',
        'Обработка листа',
        'Подробности листа',
        'Файлы и DXF',
        'Обмеры',
        'Распознавание',
      ],
      ['План и 3D рядом', 'Весь лист', 'По ширине', 'Панорама'],
    ]);
  });

  it('расчёт листов закрыт: обработки и файлов нет', () => {
    expect(labels({ processing: null, onFiles: null })[0]).toEqual([
      'Подробности листа',
      'Распознавание',
    ]);
  });
});

const LOOK: ISheetLookControl = {
  look: DEFAULT_LOOK,
  onChange: vi.fn(),
  masks: false,
  differences: false,
  overlays: true,
  lens: true,
};
const mount = (
  look: Partial<ISheetLookControl> = {},
  pdfHref: string | null = 'http://x/a.pdf',
) => {
  const menu = input();
  const onChange = vi.fn();
  render(
    <SheetMenu
      {...sheetMenuItems(menu)}
      pdfHref={pdfHref}
      look={{ ...LOOK, onChange, ...look }}
      facts={['АР1.1.pdf', 'версия файла 2', 'проверено 2 из 5']}
    />,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Меню листа' }));
  return { menu, onChange };
};
const radios = () => screen.getAllByRole('menuitemradio').map((item) => item.textContent);

describe('меню листа', () => {
  it('пункт зовёт своё действие; PDF открывается новой вкладкой; внизу файл, версия и счётчик', () => {
    const { menu } = mount();
    expect(screen.getByRole('menuitem', { name: 'Открыть PDF' })).toHaveAttribute(
      'target',
      '_blank',
    );
    expect(screen.getByTestId('sheet-facts')).toHaveTextContent('проверено 2 из 5');
    fireEvent.click(screen.getByRole('menuitem', { name: /Обработка листа/ }));
    expect(menu.processing?.onOpen).toHaveBeenCalledTimes(1);
  });

  it('распознавание - переключатель с галочкой', () => {
    const { menu } = mount({}, null);
    const item = screen.getByRole('menuitemcheckbox', { name: /Распознавание/ });
    expect(item).toHaveAttribute('aria-checked', 'false');
    fireEvent.click(item);
    expect(menu.recognition.onToggle).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('menuitem', { name: 'Открыть PDF' })).toBeNull();
  });

  it('вид наложения: на листе АР - с контурами и чистый чертёж', () => {
    const { onChange } = mount();
    expect(radios().map((text) => text?.replace('✓', ''))).toEqual([
      'Чертёж с контурами',
      'Только чертёж',
    ]);
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Только чертёж' }));
    expect(onChange).toHaveBeenCalledWith({ ...DEFAULT_LOOK, mode: 'source' });
  });

  it('лист КР при сверке этажей: ещё без заливки, одни различия и тонкие линии', () => {
    mount({ masks: true, differences: true });
    expect(radios()).toHaveLength(4);
    expect(screen.getByRole('menuitemcheckbox', { name: 'Тонкие линии' })).toBeInTheDocument();
    expect(screen.getByRole('menuitemcheckbox', { name: 'Лупа PDF ×3' })).toBeInTheDocument();
  });

  it('наложений нет: выбирать вид нечему; на касании нет и лупы', () => {
    mount({ overlays: false, lens: false });
    expect(screen.queryAllByRole('menuitemradio')).toHaveLength(0);
    expect(screen.queryByRole('menuitemcheckbox', { name: /Лупа/ })).toBeNull();
  });
});
