'use client';

import type { FC } from 'react';

import type { CadFinishRoomTypeRead, CadFinishTotalRead } from '@quantor/api-client';

import { cx } from '@/components/ui';
import {
  DASH,
  INCOMPLETE_LABEL,
  UNKNOWN_ZONES_LABEL,
  formatFinishArea,
  formatMaterialQty,
} from '@/lib/cad/finish-sheet';
import { ROOM_TYPE_LABELS, SURFACE_LABELS } from '@/lib/cad/room-types';

import { NUM, TD, TH } from './finish-table-styles';

interface ICadFinishTotalsProps {
  totals: readonly CadFinishTotalRead[];
  byRoomType: readonly CadFinishRoomTypeRead[];
}

const FIRST_COLUMN = 'sticky left-0 w-36 bg-surface text-left';

const TotalHeading: FC<{ label: string; item: CadFinishTotalRead | CadFinishRoomTypeRead }> = ({
  label,
  item,
}) => (
  <th scope="row" className={cx(TD, FIRST_COLUMN, 'font-normal')}>
    {label}
    {item.incomplete && (
      <span className="mt-1 block w-32 rounded-sm bg-warning-soft p-1 text-text">
        <strong className="block">{INCOMPLETE_LABEL}</strong>
        {UNKNOWN_ZONES_LABEL}:{' '}
        <span className="whitespace-nowrap">
          {item.unknown_zone_count} из {item.zone_count}
        </span>
      </span>
    )}
  </th>
);

/** Итоги ведомости: по слоям (поверхность, работа, материал) и по типам помещений. */
export const CadFinishTotals: FC<ICadFinishTotalsProps> = ({ totals, byRoomType }) => (
  <div className="flex min-w-0 flex-col gap-[var(--s-5)]">
    <section aria-label="Итоги по слоям" className="flex min-w-0 flex-col gap-[var(--s-2)]">
      <h4 className="text-micro font-semibold tracking-[0.06em] text-muted uppercase">
        Итоги по слоям
      </h4>
      {totals.length === 0 ? (
        <p className="text-xs text-muted">Итогов нет: слои не назначены.</p>
      ) : (
        <div tabIndex={0} className="scroll-area min-w-0 overflow-x-auto overscroll-x-contain">
          <table
            aria-label="Итоги по слоям"
            className="w-full min-w-[520px] border-collapse text-xs"
          >
            <thead>
              <tr>
                <th className={cx(TH, FIRST_COLUMN)}>Поверхность</th>
                <th className={TH}>Работа</th>
                <th className={TH}>Материал</th>
                <th className={cx(TH, 'text-right')}>Площадь, м²</th>
                <th className={cx(TH, 'text-right')}>Материал, кол-во</th>
                <th className={cx(TH, 'text-right')}>Зон</th>
              </tr>
            </thead>
            <tbody>
              {totals.map((total, index) => (
                <tr
                  key={`${total.surface}:${total.work}:${total.material ?? ''}:${index}`}
                  className="border-t border-border"
                >
                  <TotalHeading label={SURFACE_LABELS[total.surface]} item={total} />
                  <td className={TD}>{total.work}</td>
                  <td className={TD}>{total.material ?? DASH}</td>
                  <td className={NUM}>{formatFinishArea(total.area_m2)}</td>
                  <td className={NUM}>
                    {formatMaterialQty(total.material_qty, total.material_unit)}
                  </td>
                  <td className={NUM}>{total.zone_count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>

    <section
      aria-label="Итоги по типам помещений"
      className="flex min-w-0 flex-col gap-[var(--s-2)]"
    >
      <h4 className="text-micro font-semibold tracking-[0.06em] text-muted uppercase">
        Итоги по типам помещений
      </h4>
      {byRoomType.length === 0 ? (
        <p className="text-xs text-muted">Типы помещений не заданы.</p>
      ) : (
        <div tabIndex={0} className="scroll-area min-w-0 overflow-x-auto overscroll-x-contain">
          <table
            aria-label="Итоги по типам помещений"
            className="w-full min-w-[420px] border-collapse text-xs"
          >
            <thead>
              <tr>
                <th className={cx(TH, FIRST_COLUMN)}>Тип</th>
                <th className={cx(TH, 'text-right')}>Зон</th>
                <th className={cx(TH, 'text-right')}>Пол, м²</th>
                <th className={cx(TH, 'text-right')}>Стены, м²</th>
                <th className={cx(TH, 'text-right')}>Потолок, м²</th>
              </tr>
            </thead>
            <tbody>
              {byRoomType.map((item) => (
                <tr key={item.room_type} className="border-t border-border">
                  <TotalHeading label={ROOM_TYPE_LABELS[item.room_type]} item={item} />
                  <td className={NUM}>{item.zone_count}</td>
                  <td className={NUM}>{formatFinishArea(item.floor_area_m2)}</td>
                  <td className={NUM}>{formatFinishArea(item.wall_area_m2)}</td>
                  <td className={NUM}>{formatFinishArea(item.ceiling_area_m2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  </div>
);
