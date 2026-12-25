import type { CadZoneRead } from '@quantor/api-client';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { IWorkspaceCadAutoZones, IWorkspaceCadZones } from '@/components/workspace/cad/types';

import { CadZonesPanel } from './CadZonesPanel';

const zone = (patch: Partial<CadZoneRead>): CadZoneRead => ({
  id: 'z1',
  revision_id: 'r1',
  page_index: 0,
  kind: 'room_apartment',
  apartment_no: '0042',
  room_mark: '3-1/6',
  name: null,
  points: [
    [0.1, 0.1],
    [0.3, 0.1],
    [0.3, 0.3],
  ],
  door_height_mm: null,
  parking_type: null,
  room_type: null,
  room_type_source: null,
  finish_template_id: null,
  area_m2: 12.5,
  perimeter_m: 14,
  width_m: null,
  calibration_missing: false,
  geometry_issue: null,
  source: 'human',
  generator_version: null,
  expl_area_m2: null,
  notes: [],
  quality_status: 'ok',
  quality_reason: null,
  quality_accepted_by: null,
  quality_accepted_at: null,
  created_at: '2026-11-10T00:00:00Z',
  updated_at: '2026-11-10T00:00:00Z',
  ...patch,
});

const props = (patch: Partial<IWorkspaceCadZones> = {}): IWorkspaceCadZones => ({
  zones: [],
  loading: false,
  loadError: null,
  onReload: vi.fn(),
  kind: 'room_apartment',
  onKindChange: vi.fn(),
  apartmentNo: '',
  onApartmentNoChange: vi.fn(),
  roomMark: '',
  onRoomMarkChange: vi.fn(),
  doorHeight: '2100',
  onDoorHeightChange: vi.fn(),
  parkingType: 'permanent',
  onParkingTypeChange: vi.fn(),
  onSetParkingType: vi.fn(),
  drawing: false,
  drawDisabledReason: null,
  onStartDrawing: vi.fn(),
  onStopDrawing: vi.fn(),
  activeId: null,
  onActivate: vi.fn(),
  saving: false,
  error: null,
  onRename: vi.fn(),
  onDelete: vi.fn(),
  shapeEdit: null,
  shapeEditDisabledReason: null,
  onStartEdit: vi.fn(),
  onStartSplit: vi.fn(),
  ...patch,
});

describe('CadZonesPanel', () => {
  it('форма скрыта до нажатия «Отрисовать зону»; затем есть выбор вида и поля квартиры', () => {
    render(<CadZonesPanel {...props()} />);
    expect(screen.queryByTestId('cad-zone-form')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Отрисовать зону' }));
    expect(screen.getByRole('button', { name: 'Помещение квартиры' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'МОП' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Дверь' })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: '№ квартиры' })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Марка помещения' })).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'Высота, мм' })).toBeNull();
  });

  it('у двери - высота, без № квартиры и марки; выбор вида уходит наружу', () => {
    const onKindChange = vi.fn();
    render(<CadZonesPanel {...props({ kind: 'door', onKindChange })} />);
    fireEvent.click(screen.getByRole('button', { name: 'Отрисовать зону' }));
    expect(screen.getByRole('textbox', { name: 'Высота, мм' })).toHaveValue('2100');
    expect(screen.queryByRole('textbox', { name: '№ квартиры' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'МОП' }));
    expect(onKindChange).toHaveBeenCalledWith('room_mop');
  });

  it('«Рисовать» заблокирована с причиной, пока поле не заполнено', () => {
    const onStartDrawing = vi.fn();
    render(
      <CadZonesPanel {...props({ drawDisabledReason: 'Укажите № квартиры.', onStartDrawing })} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Отрисовать зону' }));
    expect(screen.getByRole('button', { name: 'Рисовать' })).toBeDisabled();
    expect(screen.getByText('Укажите № квартиры.')).toBeInTheDocument();
  });

  it('«Рисовать» запускает режим; в режиме есть подсказка и «Закончить рисование»', () => {
    const onStartDrawing = vi.fn();
    const onStopDrawing = vi.fn();
    const { rerender } = render(
      <CadZonesPanel {...props({ apartmentNo: '12', onStartDrawing })} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Отрисовать зону' }));
    fireEvent.click(screen.getByRole('button', { name: 'Рисовать' }));
    expect(onStartDrawing).toHaveBeenCalledTimes(1);

    rerender(<CadZonesPanel {...props({ apartmentNo: '12', drawing: true, onStopDrawing })} />);
    expect(screen.getByText(/Enter, двойной щелчок/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Закончить рисование' }));
    expect(onStopDrawing).toHaveBeenCalledTimes(1);
  });

  it('список: группы с суммами, «нет калибровки» вместо нуля', () => {
    render(
      <CadZonesPanel
        {...props({
          zones: [
            zone({ id: 'a', area_m2: 10 }),
            zone({ id: 'b', area_m2: 2.5 }),
            zone({
              id: 'c',
              kind: 'room_mop',
              apartment_no: null,
              area_m2: null,
              calibration_missing: true,
            }),
            zone({
              id: 'd',
              kind: 'door',
              apartment_no: null,
              room_mark: null,
              area_m2: null,
              perimeter_m: null,
              width_m: 0.9,
              door_height_mm: 2100,
            }),
          ],
        })}
      />,
    );
    const apartment = screen.getByRole('heading', { name: /Кв\. 0042/ });
    expect(apartment).toHaveTextContent('12,50');
    const mop = screen.getByRole('heading', { name: /МОП/ });
    expect(mop).toHaveTextContent('нет калибровки');
    expect(mop).not.toHaveTextContent('0,00');
    expect(screen.getByRole('heading', { name: /Двери/ })).toHaveTextContent('1 шт.');
    expect(screen.queryByText('900 × 2100 мм')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Развернуть все' }));
    expect(screen.getByText('900 × 2100 мм')).toBeInTheDocument();
  });

  it('строка: выделить, переименовать (Enter), удалить с подтверждением', () => {
    const onActivate = vi.fn();
    const onRename = vi.fn();
    const onDelete = vi.fn();
    const base = { zones: [zone({ id: 'a' })], onActivate, onRename, onDelete };
    const { rerender } = render(<CadZonesPanel {...props(base)} />);
    const list = screen.getByTestId('cad-zone-list');
    expect(within(list).queryByRole('button', { name: 'Переименовать' })).toBeNull();
    fireEvent.click(within(list).getByRole('button', { name: /Кв\. 0042/ }));
    fireEvent.click(within(list).getByRole('button', { name: /3-1\/6/ }));
    expect(onActivate).toHaveBeenCalledWith('a');
    rerender(<CadZonesPanel {...props({ ...base, activeId: 'a' })} />);

    fireEvent.click(within(list).getByRole('button', { name: 'Переименовать' }));
    const field = within(list).getByRole('textbox', { name: 'Название зоны' });
    fireEvent.change(field, { target: { value: 'Кухня' } });
    fireEvent.submit(field.closest('form') as HTMLFormElement);
    expect(onRename).toHaveBeenCalledWith('a', 'Кухня');

    fireEvent.click(within(list).getByRole('button', { name: 'Удалить' }));
    expect(onDelete).not.toHaveBeenCalled();
    expect(within(list).getByText('Удалить зону?')).toBeInTheDocument();
    fireEvent.click(within(list).getAllByRole('button', { name: 'Удалить' })[0] as HTMLElement);
    expect(onDelete).toHaveBeenCalledWith('a');
  });

  it('у машино-места при рисовании - выбор типа, без № квартиры и марки', () => {
    const onParkingTypeChange = vi.fn();
    render(
      <CadZonesPanel
        {...props({ kind: 'parking_space', parkingType: 'guest', onParkingTypeChange })}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Отрисовать зону' }));
    expect(screen.getByRole('button', { name: 'Машино-место' })).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: '№ квартиры' })).toBeNull();
    expect(screen.queryByRole('textbox', { name: 'Марка помещения' })).toBeNull();
    const select = screen.getByRole('combobox', { name: 'Тип машино-места' });
    expect(select).toHaveValue('guest');
    expect(within(select).getAllByRole('option')).toHaveLength(10);
    fireEvent.change(select, { target: { value: 'mgn_m1_3' } });
    expect(onParkingTypeChange).toHaveBeenCalledWith('mgn_m1_3');
  });

  it('список: сводка «Машино-места: N» по типам и смена типа у места', () => {
    const onSetParkingType = vi.fn();
    const space = (id: string, type: CadZoneRead['parking_type'], area: number) =>
      zone({
        id,
        kind: 'parking_space',
        apartment_no: null,
        room_mark: null,
        parking_type: type,
        area_m2: area,
      });
    render(
      <CadZonesPanel
        {...props({
          activeId: 'a',
          zones: [
            space('a', 'permanent', 13.25),
            space('b', 'permanent', 13.25),
            space('c', 'guest', 12),
          ],
          onSetParkingType,
        })}
      />,
    );
    const summary = screen.getByTestId('cad-parking-summary');
    expect(screen.getByRole('heading', { name: /Машино-места: 3/ })).toHaveTextContent('38,50');
    const [byPermanent, byGuest] = within(summary).getAllByRole('listitem');
    expect(within(summary).queryByRole('combobox')).toBeNull();
    expect(byPermanent).toHaveTextContent('Постоянное хранение');
    expect(byPermanent).toHaveTextContent('2 шт. · 26,50');
    expect(byGuest).toHaveTextContent('Гостевое');
    expect(byGuest).toHaveTextContent('1 шт. · 12,00');

    // Тип правится только у выделенного места.
    expect(screen.getAllByRole('combobox')).toHaveLength(1);
    fireEvent.change(screen.getByRole('combobox', { name: /Тип места/ }), {
      target: { value: 'medium' },
    });
    expect(onSetParkingType).toHaveBeenCalledWith('a', 'medium');
  });

  it('отказ сервера и ошибка загрузки показываются, повтор перечитывает список', () => {
    const onReload = vi.fn();
    render(
      <CadZonesPanel {...props({ error: 'Контур пересекается', loadError: 'сеть', onReload })} />,
    );
    expect(screen.getByText('Контур пересекается')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }));
    expect(onReload).toHaveBeenCalledTimes(1);
  });
  it('у выбранной зоны-помещения есть «Изменить контур» и «Разрезать»; у двери и невыбранной - нет', () => {
    const onStartEdit = vi.fn();
    const onStartSplit = vi.fn();
    const zones = [
      zone({ id: 'a' }),
      zone({ id: 'b', kind: 'room_mop', apartment_no: null }),
      zone({ id: 'd', kind: 'door', apartment_no: null, room_mark: null }),
    ];
    const { rerender } = render(
      <CadZonesPanel {...props({ zones, activeId: null, onStartEdit, onStartSplit })} />,
    );
    expect(screen.queryByRole('button', { name: 'Изменить контур' })).toBeNull();

    rerender(<CadZonesPanel {...props({ zones, activeId: 'a', onStartEdit, onStartSplit })} />);
    fireEvent.click(screen.getByRole('button', { name: 'Изменить контур' }));
    expect(onStartEdit).toHaveBeenCalledWith('a');
    fireEvent.click(screen.getByRole('button', { name: 'Разрезать' }));
    expect(onStartSplit).toHaveBeenCalledWith('a');

    rerender(<CadZonesPanel {...props({ zones, activeId: 'd', onStartEdit, onStartSplit })} />);
    expect(screen.queryByRole('button', { name: 'Изменить контур' })).toBeNull();
  });

  it('пока идёт правка или нельзя править, кнопки контура отключены', () => {
    const zones = [zone({ id: 'a' })];
    const { rerender } = render(
      <CadZonesPanel {...props({ zones, activeId: 'a', shapeEdit: { id: 'a', mode: 'edit' } })} />,
    );
    expect(screen.getByRole('button', { name: 'Изменить контур' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Разрезать' })).toBeDisabled();

    rerender(
      <CadZonesPanel
        {...props({ zones, activeId: 'a', shapeEditDisabledReason: 'Сначала закончите отметку.' })}
      />,
    );
    expect(screen.getByRole('button', { name: 'Разрезать' })).toBeDisabled();
  });

  describe('автоматическая разметка', () => {
    const auto = (patch: Partial<IWorkspaceCadAutoZones> = {}): IWorkspaceCadAutoZones => ({
      onStart: vi.fn(),
      starting: false,
      error: null,
      ...patch,
    });

    it('кнопки нет без autoZones', () => {
      render(<CadZonesPanel {...props()} />);
      expect(screen.queryByRole('button', { name: 'Разметить автоматически' })).toBeNull();
    });

    it('клик вызывает onStart', () => {
      const onStart = vi.fn();
      render(<CadZonesPanel {...props({ autoZones: auto({ onStart }) })} />);
      fireEvent.click(screen.getByRole('button', { name: 'Разметить автоматически' }));
      expect(onStart).toHaveBeenCalledTimes(1);
    });

    it('на листе с зонами кнопки нет: сервер отказывает при существующих зонах', () => {
      render(<CadZonesPanel {...props({ zones: [zone({})], autoZones: auto() })} />);
      expect(screen.queryByRole('button', { name: 'Разметить автоматически' })).toBeNull();
    });

    it('во время рисования кнопка отключена', () => {
      render(<CadZonesPanel {...props({ drawing: true, autoZones: auto() })} />);
      expect(screen.getByRole('button', { name: 'Разметить автоматически' })).toBeDisabled();
    });

    it('пока идёт постановка или задание, повторный клик не вызывает onStart', () => {
      const onStart = vi.fn();
      render(<CadZonesPanel {...props({ autoZones: auto({ onStart, starting: true }) })} />);
      fireEvent.click(screen.getByRole('button', { name: /Разметить автоматически/ }));
      expect(onStart).not.toHaveBeenCalled();
    });

    it('показывает отказ запуска', () => {
      render(
        <CadZonesPanel {...props({ autoZones: auto({ error: 'Исполнитель недоступен' }) })} />,
      );
      expect(screen.getByRole('alert')).toHaveTextContent('Исполнитель недоступен');
    });
  });
});

describe('CadZonesPanel без права правки', () => {
  const room = zone({});
  const open = (canEdit: boolean) => {
    render(<CadZonesPanel {...props({ zones: [room], activeId: room.id })} canEdit={canEdit} />);
  };

  it('нет рисования и действий у выделенной зоны, список и площадь видны', () => {
    open(false);
    expect(screen.getByTestId('cad-zone-list')).toHaveTextContent('3-1/6');
    for (const name of ['Отрисовать зону', 'Переименовать', 'Удалить', 'Изменить контур']) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
    expect(screen.queryByRole('button', { name: 'Разрезать' })).toBeNull();
    expect(screen.queryByRole('combobox')).toBeNull();
  });

  it('с правом действия есть', () => {
    open(true);
    for (const name of ['Отрисовать зону', 'Переименовать', 'Удалить', 'Изменить контур']) {
      expect(screen.getByRole('button', { name })).toBeInTheDocument();
    }
  });
});
