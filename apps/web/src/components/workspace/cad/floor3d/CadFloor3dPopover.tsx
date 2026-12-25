'use client';

import type { CadConstructionsRead, CadFloor3dRead } from '@quantor/api-client';
import type { FC, ReactNode } from 'react';

import { Button } from '@/components/ui';
import { KIND_LABELS, constructionTitle } from '@/lib/cad/construction-labels';
import { formatMeters } from '@/lib/cad/floor3d-geometry';
import { heightSourceText } from '@/lib/cad/floor3d-heights';
import type { IFloor3dPick } from '@/lib/cad/floor3d-scene';
import { findConstruction, slabTotals, wallQuantities } from '@/lib/cad/floor3d-volume';
import { formatNumber } from '@/lib/cad/view-format';

import { CadFloor3dPopoverFrame } from './CadFloor3dPopoverFrame';

const HOLE_STATE_TEXT = {
  candidate: 'кандидат, решения нет',
  enabled: 'отверстие',
  disabled: 'не отверстие',
} as const;

const LINTEL_MATERIAL_TEXT = {
  monolith: 'монолит',
  masonry: 'кладка',
  frame_partition: 'каркасная перегородка',
} as const;

interface ICadFloor3dPopoverProps {
  readonly pick: IFloor3dPick;
  readonly model: CadFloor3dRead;
  /** Конструкции листа (тот же запрос, что у вкладки): источник длины, площади и объёма стены. */
  readonly constructions?: Pick<CadConstructionsRead, 'constructions'> | null;
  /** Точка клика от угла холста и размер холста, px. */
  readonly anchor: { readonly x: number; readonly y: number };
  readonly bounds: { readonly width: number; readonly height: number };
  readonly saving: boolean;
  readonly error: string | null;
  readonly onDecide: (key: string, enabled: boolean) => void;
  /** Выбрать стену-владельца проёма: плашка переключается на неё. */
  readonly onSelectHost?: (id: string) => void;
  readonly onClose: () => void;
  /** Величины стены и плиты показывает карточка правой панели: здесь остаются только отметки. */
  readonly cardInPanel?: boolean;
}

const Row: FC<{ readonly label: string; readonly value: string }> = ({ label, value }) => (
  <p className="text-xs [overflow-wrap:anywhere]">
    <span className="text-muted">{label}: </span>
    {value}
  </p>
);

const WALL_FAMILY_TEXT = {
  masonry: 'кладка',
  monolith: 'монолит',
  frame_partition: 'каркасная перегородка',
} as const;

/**
 * Карточка элемента у курсора: только просмотр (объёмов не считает), у отверстия - решение человека.
 * Кнопки по состоянию: кандидат - обе, включено - «Не отверстие», выключено - «Отверстие».
 */
export const CadFloor3dPopover: FC<ICadFloor3dPopoverProps> = ({
  pick,
  model,
  constructions = null,
  anchor,
  bounds,
  saving,
  error,
  onDecide,
  onSelectHost,
  onClose,
  cardInPanel = false,
}) => {
  const inPanel = cardInPanel;
  let title = '';
  let body: ReactNode = null;

  // Стена-владелец проёма: строка и кнопка только когда владелец известен и есть в списке конструкций.
  const hostBlock = (hostId: string | null | undefined): ReactNode => {
    const host = hostId ? findConstruction(constructions, hostId) : null;
    if (host === null || !hostId) return null;
    return (
      <>
        <Row label="Стена" value={constructionTitle(host)} />
        <div className="flex flex-wrap gap-[var(--s-3)] pt-[var(--s-2)]">
          <Button className="max-md:h-[44px]" onClick={() => onSelectHost?.(hostId)}>
            Выбрать стену
          </Button>
        </div>
      </>
    );
  };

  if (
    pick.kind === 'prism' &&
    (pick.category === 'masonry' ||
      pick.category === 'monolith' ||
      pick.category === 'frame_partition')
  ) {
    const wall = model.walls.find((item) => item.construction_key === pick.id);
    if (!wall) return null;
    title = KIND_LABELS[wall.kind];
    const top = wall.z_top_mm;
    const quantities = wallQuantities(constructions, wall.construction_key);
    // Каркасная перегородка меряется площадью: объёма у неё нет, строку не показываем.
    const framePartition = wall.family === 'frame_partition';
    const orUndefined = (value: number | null | undefined, digits: number, unit: string): string =>
      value === null || value === undefined ? 'не определено' : formatNumber(value, digits, unit);
    body = (
      <>
        {!inPanel && (
          <>
            <Row label="Семейство" value={WALL_FAMILY_TEXT[wall.family]} />
            <Row
              label="Толщина (номинал)"
              value={
                wall.thickness_nominal_mm === null
                  ? 'не определена'
                  : `${wall.thickness_nominal_mm} мм`
              }
            />
          </>
        )}
        <Row label="Низ, м" value={formatMeters(wall.z_bottom_mm)} />
        <Row label="Верх, м" value={top === null ? 'не определён' : formatMeters(top)} />
        <Row
          label="Высота стены, м"
          value={top === null ? 'не определена' : formatMeters(top - wall.z_bottom_mm)}
        />
        {!inPanel && (
          <>
            <Row label="Длина по оси" value={orUndefined(quantities?.lengthM, 2, 'м')} />
            <Row label="Высота в расчёте" value={orUndefined(quantities?.heightMm, 0, 'мм')} />
            <Row label="Площадь стены" value={orUndefined(quantities?.wallAreaM2, 2, 'м²')} />
          </>
        )}
        {framePartition || inPanel ? null : quantities === null || quantities.volumeM3 === null ? (
          <p className="text-xs text-muted">Объём не определён</p>
        ) : (
          <Row label="Объём" value={formatNumber(quantities.volumeM3, 3, 'м³')} />
        )}
        {quantities !== null && !inPanel && (
          <Row label="Состояние" value={quantities.accepted ? 'принято' : 'проверить'} />
        )}
      </>
    );
  } else if (pick.kind === 'prism' && pick.category === 'slab') {
    // Сумму частей плиты карточка панели не показывает: она о выбранной части.
    const parts = constructions?.constructions.filter((item) => item.kind === 'floor_slab') ?? [];
    if (inPanel && parts.length === 1) return null;
    // Величины плиты - из конструкций листа: сумма частей (`slab`, `slab-N`); вид ничего не считает.
    const slab = slabTotals(constructions);
    title = KIND_LABELS.floor_slab;
    const orUndefined = (value: number | null | undefined, digits: number, unit: string): string =>
      value === null || value === undefined ? 'не определена' : formatNumber(value, digits, unit);
    body =
      slab === null ? (
        <p className="text-xs text-muted">Плита не посчитана</p>
      ) : (
        <>
          <Row label="Площадь (нетто)" value={orUndefined(slab.areaM2, 2, 'м²')} />
          <Row label="Толщина" value={orUndefined(slab.thicknessMm, 0, 'мм')} />
          {slab.volumeM3 === null || slab.volumeM3 === undefined ? (
            <p className="text-xs text-muted">Объём не определён</p>
          ) : (
            <Row label="Объём" value={formatNumber(slab.volumeM3, 3, 'м³')} />
          )}
        </>
      );
  } else if (pick.kind === 'prism' && pick.category === 'lintel') {
    const lintel = model.lintels.find((item) => item.opening_id === pick.id);
    if (!lintel) return null;
    const monolith = lintel.material === 'monolith';
    const over =
      lintel.kind === 'door'
        ? 'над дверью'
        : lintel.kind === 'window'
          ? 'над окном'
          : 'над проёмом';
    title = `${monolith ? 'Монолит' : 'Перемычка'} ${over}`;
    body = (
      <>
        <Row
          label="Материал"
          value={lintel.material ? LINTEL_MATERIAL_TEXT[lintel.material] : 'не определён'}
        />
        <Row
          label="Высота двери"
          value={`${lintel.door_height_mm} мм (${heightSourceText(lintel.door_height_source)})`}
        />
        <Row label="Низ, м" value={formatMeters(lintel.z_bottom_mm)} />
        <Row label="Верх, м" value={formatMeters(lintel.z_top_mm)} />
        {hostBlock(lintel.host_id)}
      </>
    );
  } else if (pick.kind === 'prism' && (pick.category === 'sill' || pick.category === 'glass')) {
    const win = (model.windows ?? []).find((item) => item.opening_id === pick.id);
    if (!win) return null;
    const manual = win.source === 'manual';
    title = manual ? 'Окно по ручному вводу листа' : 'Окно по фасаду';
    const mm = (value: number | null | undefined): string =>
      value === null || value === undefined || !Number.isFinite(value) ? '—' : `${value} мм`;
    const height =
      Number.isFinite(win.head_mm) && Number.isFinite(win.sill_mm)
        ? win.head_mm - win.sill_mm
        : null;
    body = (
      <>
        <Row label="Подоконник от чистого пола" value={mm(win.sill_mm)} />
        <Row label="Верх окна от чистого пола" value={mm(win.head_mm)} />
        <Row label="Высота окна" value={mm(height)} />
        <Row label="Низ, м" value={formatMeters(win.sill_z_top_mm)} />
        <Row label="Верх, м" value={formatMeters(win.glass_z_top_mm)} />
        {manual ? (
          <>
            <Row
              label="Источник"
              value={`Окно по ручному вводу листа: подоконник ${mm(win.sill_mm)}, верх ${mm(win.head_mm)}`}
            />
            <Row label="Статус" value="принято человеком (ввод листа)" />
          </>
        ) : (
          <>
            <Row
              label="Фасад"
              value={`${win.facade_title || '—'} (стр. ${
                win.facade_page_index === null || win.facade_page_index === undefined
                  ? '—'
                  : win.facade_page_index + 1
              })`}
            />
            <Row
              label="Статус"
              value={win.accepted ? 'вид фасада принят' : 'кандидат: вид фасада не принят'}
            />
          </>
        )}
        {hostBlock(win.host_id)}
      </>
    );
  } else if (pick.kind === 'prism' && pick.category === 'door') {
    const door = (model.doors ?? []).find((item) => item.opening_id === pick.id);
    if (!door) return null;
    title = 'Дверь';
    body = (
      <>
        <Row
          label="Высота двери"
          value={`${door.door_height_mm} мм (${heightSourceText(door.door_height_source)})`}
        />
        <Row label="Низ, м" value={formatMeters(door.z_bottom_mm)} />
        <Row label="Верх, м" value={formatMeters(door.z_top_mm)} />
        {hostBlock(door.host_id)}
      </>
    );
  } else if (pick.kind === 'hole') {
    const hole = model.slab_holes.find((item) => item.key === pick.id);
    if (!hole) return null;
    title = 'Отверстие плиты';
    body = (
      <>
        <Row
          label="Площадь"
          value={`${hole.area_m2.toLocaleString('ru-RU', { maximumFractionDigits: 3 })} м²`}
        />
        <Row label="Состояние" value={HOLE_STATE_TEXT[hole.state]} />
        <div className="flex flex-wrap gap-[var(--s-3)] pt-[var(--s-2)]">
          {hole.state !== 'enabled' && (
            <Button
              disabled={saving}
              className="max-md:h-[44px]"
              onClick={() => onDecide(hole.key, true)}
            >
              Отверстие
            </Button>
          )}
          {hole.state !== 'disabled' && (
            <Button
              disabled={saving}
              className="max-md:h-[44px]"
              onClick={() => onDecide(hole.key, false)}
            >
              Не отверстие
            </Button>
          )}
        </div>
      </>
    );
  } else {
    return null;
  }

  return (
    <CadFloor3dPopoverFrame title={title} anchor={anchor} bounds={bounds} onClose={onClose}>
      {body}
      {error !== null && (
        <p role="alert" className="text-xs text-danger [overflow-wrap:anywhere]">
          {error}
        </p>
      )}
    </CadFloor3dPopoverFrame>
  );
};
