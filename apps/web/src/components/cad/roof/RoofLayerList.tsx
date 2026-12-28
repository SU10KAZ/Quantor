'use client';

import type { FC } from 'react';

import type { CadRoofLayerRead } from '@quantor/api-client';

import { formatRoofArea, formatRoofThickness, formatRoofVolume } from '@/lib/cad/roof';
import { formatNumber } from '@/lib/cad/view-format';

interface IRoofLayerListProps {
  /** Номер участка по порядку ведомости. */
  number: number;
  layers: readonly CadRoofLayerRead[];
}

/** Слои принятого участка. Список, а не таблица: столбцы в панель 300 px не помещаются. */
export const RoofLayerList: FC<IRoofLayerListProps> = ({ number, layers }) => (
  <details className="min-w-0">
    <summary className="cursor-pointer text-xs text-accent max-md:leading-[44px]">
      Слои состава: {layers.length}
    </summary>
    <ul
      aria-label={`Слои участка ${number}`}
      className="m-0 flex list-none flex-col p-0 text-micro"
    >
      {layers.map((layer, index) => (
        <li key={index} className="border-t border-border py-[var(--s-2)] [overflow-wrap:anywhere]">
          <p className="font-medium">
            {layer.work}
            {layer.coats > 1 && ` ×${layer.coats}`}
            {layer.by_slope && ', по уклону'}
          </p>
          {layer.material !== null && <p className="text-muted">{layer.material}</p>}
          <p>{formatRoofThickness(layer)}</p>
          {layer.thickness_max_mm !== null && (
            <p>Предел толщины: {formatNumber(layer.thickness_max_mm, 1, 'мм')}</p>
          )}
          <p>Площадь: {formatRoofArea(layer.area_m2)}</p>
          <p>Объём: {formatRoofVolume(layer)}</p>
          {layer.upstand_area_m2 !== null && (
            <p>
              Завод на стены и парапет, {formatNumber(layer.upstand_mm, 1, 'мм')}: ещё{' '}
              {formatRoofArea(layer.upstand_area_m2)}
              {layer.upstand_volume_m3 !== null &&
                `, ${formatNumber(layer.upstand_volume_m3, 2, 'м³')}`}
              <span className="block text-muted">по всей границе участка</span>
            </p>
          )}
        </li>
      ))}
    </ul>
  </details>
);
