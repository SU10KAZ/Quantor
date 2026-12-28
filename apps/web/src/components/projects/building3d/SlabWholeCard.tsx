'use client';

import type { CadSlabFloorRead, CadSlabPreviewRead } from '@quantor/api-client';
import type { FC } from 'react';

import { Button } from '@/components/ui';
import { siteTokens } from '@/lib/cad/building-viewer-colors';

import { useBuildingChrome } from './shell/building-chrome';
import { Disclosure } from './shell/Disclosure';
import { QuantityList } from './shell/QuantityList';
import { WholeCard } from './shell/WholeCard';

const fmt = new Intl.NumberFormat('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

interface ISlabWholeCardProps {
  readonly data: CadSlabPreviewRead;
  readonly grid: string;
  /** Этажи корпуса снизу вверх. */
  readonly rows: readonly CadSlabFloorRead[];
  readonly onSelect: (floor: number) => void;
  readonly onCheck: (row: CadSlabFloorRead) => void;
}

/** Всё здание по листам КР: объём плит корпусов и таблица по этажам. Числа - из ответа сервера. */
export const SlabWholeCard: FC<ISlabWholeCardProps> = ({ data, grid, rows, onSelect, onCheck }) => {
  const { masksUnverified } = useBuildingChrome();
  const grids = Object.entries(data.by_grid_m3);
  return (
    <WholeCard>
      <div>
        <QuantityList
          state={masksUnverified ? 'review' : 'done'}
          rows={[
            ...(grids.length > 1
              ? grids.map(([key, value]) => ({ key, label: `Плиты корпуса ${key}`, value }))
              : []),
            {
              key: 'total',
              label: grids.length > 1 ? 'Плиты всех корпусов' : 'Плиты',
              value: data.total_m3,
            },
          ].map((row) => ({ ...row, unit: 'м³', token: siteTokens.slab }))}
        />
        <p className="text-xs text-muted">В объёме нет стен, колонн, утолщений и балок</p>
      </div>
      <Disclosure title={`Плиты корпуса ${grid} по этажам`}>
        <table className="w-full text-right text-xs tabular-nums">
          <thead className="text-muted">
            <tr>
              <th className="text-left font-medium">Этаж</th>
              <th className="font-medium">мм</th>
              <th className="font-medium">Нетто, м²</th>
              <th className="font-medium">Объём, м³</th>
              <th>
                <span className="sr-only">Сверка</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.floor} className="border-t border-border">
                <td className="text-left">
                  <button
                    type="button"
                    className="min-h-[44px] w-full min-w-[44px] cursor-pointer text-left underline lg:min-h-[32px]"
                    onClick={() => onSelect(row.floor)}
                  >
                    {row.floor}
                  </button>
                </td>
                <td>{row.thickness_mm}</td>
                <td>{fmt.format(row.area_m2)}</td>
                <td>{fmt.format(row.volume_m3)}</td>
                <td>
                  <Button
                    variant="ghost"
                    className="text-accent"
                    aria-label={`Сверить этаж ${row.floor} с соседним`}
                    onClick={() => onCheck(row)}
                  >
                    Сверить
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Disclosure>
      <Disclosure title="Как построена модель">
        <div className="flex flex-col gap-[var(--s-3)] text-xs text-muted [overflow-wrap:anywhere]">
          <p>
            {data.filename}. Стены и колонны корпуса:{' '}
            {rows.reduce((sum, row) => sum + (data.verticals_m[row.view]?.length ?? 0), 0)}. Они
            показаны условно до низа следующей плиты, без неё видны только контуры.
          </p>
          <p>
            Включены совмещённые планы с одной сеткой, проверенным масштабом, одной толщиной и
            подтверждёнными отметками. Вырезы учтены в площади нетто.
          </p>
          <p title={data.inputs_sha256}>
            Контуры {data.snapshot_sha256.slice(0, 12)}, PDF {data.source_sha256.slice(0, 12)}
          </p>
        </div>
      </Disclosure>
    </WholeCard>
  );
};
