import { fireEvent, render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { expect, it, vi } from 'vitest';

import { DEFAULT_LOOK } from '@/components/viewer/DrawingViewport';
import { SHEET_STATUS } from '@/lib/sheet-status';

import { SheetHeader } from './SheetHeader';
import type { ISheetViews } from './SheetRow';

vi.mock('@/components/shell/TopBar', () => ({ TopBar: () => null }));

const mount = (views: ISheetViews | null, phone = true) => {
  const props: ComponentProps<typeof SheetHeader> = {
    project: { id: 'p1', name: 'Объект' },
    sheetsHref: '/projects/p1/workspace',
    phone,
    compact: phone,
    tabs: { tabs: [], active: 1, onActivate: vi.fn(), onClose: vi.fn() },
    row: {
      heading: {
        title: 'План 16 этажа',
        place: 'АР1.1, лист 18',
        tooltip: '',
        status: SHEET_STATUS.review,
        busy: false,
        detail: null,
        oldRun: false,
      },
      views,
      switcher: null,
      remark: null,
      decision: null,
    },
    notes: { notes: [], approval: null, closes: [] },
    menu: () => ({
      items: [],
      view: [],
      pdfHref: null,
      facts: [],
      look: {
        look: DEFAULT_LOOK,
        onChange: vi.fn(),
        masks: false,
        differences: false,
        overlays: false,
        lens: false,
      },
    }),
    processing: null,
    problemAnchor: null,
    onProblemClose: vi.fn(),
  };
  render(<SheetHeader {...props} />);
};
const openMenu = () => fireEvent.click(screen.getByRole('button', { name: 'Меню листа' }));

it('телефон: вид листа переключают в меню, а не в тесной строке', () => {
  const onChange = vi.fn();
  mount({ items: [1, 2], value: 1, onChange });
  expect(screen.queryByText('Вид 2')).toBeNull();
  openMenu();
  expect(screen.getByRole('menuitemradio', { name: 'Вид 1' })).toHaveAttribute(
    'aria-checked',
    'true',
  );
  const second = screen.getByRole('menuitemradio', { name: 'Вид 2' });
  expect(second).toHaveClass('max-lg:min-h-[44px]');
  fireEvent.click(second);
  expect(onChange).toHaveBeenCalledExactlyOnceWith(2);
});

it('телефон, вид один - выбирать нечего', () => {
  mount(null);
  openMenu();
  expect(screen.queryByRole('group', { name: 'Вид листа' })).toBeNull();
});

it('широкий экран: переключатель в строке, в меню его нет', () => {
  mount({ items: [1, 2], value: 1, onChange: vi.fn() }, false);
  openMenu();
  expect(screen.getByRole('button', { name: 'Вид 2' })).toBeInTheDocument();
  expect(screen.queryByRole('menuitemradio')).toBeNull();
});

it('телефон: при нескольких видах строка листа называет открытый', () => {
  mount({ items: [1, 2], value: 2, onChange: vi.fn() });
  expect(screen.getByText('Вид 2, АР1.1, лист 18')).toBeInTheDocument();
});
