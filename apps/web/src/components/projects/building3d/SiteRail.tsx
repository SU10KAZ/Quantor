'use client';

import type { CadDraftHeightsRead, CadSiteLevelRead } from '@quantor/api-client';
import type { FC } from 'react';

import { elevationText } from '@/lib/cad/floor-names';
import { siteKey, siteZones, type SiteZone } from '@/lib/cad/mask-site';
import type { SheetState } from '@/lib/cad/sheet-state';

import { modelSelect } from './model-select';
import { FloorRail } from './shell/FloorRail';

const ZONES = ['tower', 'podium', 'underground'] as const;

interface ISiteRailProps {
  readonly rows: readonly CadSiteLevelRead[];
  readonly zone: SiteZone;
  /** Черновик и связка томов показаны целиком: части здания не выбирают. */
  readonly onZone: ((zone: SiteZone) => void) | null;
  /** Название черновика вместо частей здания. */
  readonly title: string | null;
  readonly heights?: CadDraftHeightsRead;
  /** Этажи с пробной высотой; скрыты вместе с ней. */
  readonly estimated: ReadonlySet<string>;
  readonly unconfirmed: Pick<ReadonlySet<string>, 'has'> | undefined;
  readonly nameOf: (row: CadSiteLevelRead) => string;
  readonly stateOf: (row: CadSiteLevelRead) => SheetState | null;
  readonly selectedKey: string | null;
  readonly onWhole: () => void;
  readonly onSelect: (row: CadSiteLevelRead) => void;
  readonly onHover: (key: string | null) => void;
}

/** Уровни сборки объекта по частям здания, с пометками о высотах. */
export const SiteRail: FC<ISiteRailProps> = ({
  rows,
  zone,
  onZone,
  title,
  heights,
  estimated,
  unconfirmed,
  nameOf,
  stateOf,
  selectedKey,
  onWhole,
  onSelect,
  onHover,
}) => {
  const markOf = (row: CadSiteLevelRead) => {
    const key = siteKey(row);
    const status = heights?.levels[key];
    const changed = status ? Object.keys(status.parts_mm).length : 0;
    let doubt: string | null = null;
    if (estimated.has(key)) doubt = `Пробная высота ${status?.suggested_mm} мм`;
    else if (unconfirmed?.has(key)) doubt = 'Высота на проверке';
    return (
      <>
        {status?.can_undo && (
          <span className="block text-xs font-normal text-success">
            {changed ? `Задано по контурам: ${changed}` : 'Есть правка'}
          </span>
        )}
        {doubt && <span className="block text-xs font-normal text-warning">{doubt}</span>}
      </>
    );
  };
  return (
    <FloorRail
      picker={
        onZone && (
          <select
            aria-label="Часть здания"
            className={`${modelSelect} w-full`}
            value={zone}
            onChange={(event) => {
              const next = event.target.value;
              if (next === 'all' || ZONES.some((value) => value === next)) onZone(next as SiteZone);
            }}
          >
            {Object.entries(siteZones).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        )
      }
      groups={ZONES.flatMap((group) => {
        const list = rows.filter((row) => (zone === 'all' ? row.zone : zone) === group);
        return list.length === 0
          ? []
          : [
              {
                key: group,
                label: title ?? siteZones[group],
                floors: [...list]
                  .sort((a, b) => b.top_mm - a.top_mm)
                  .map((row) => ({
                    key: siteKey(row),
                    name: nameOf(row),
                    note: elevationText(row.top_mm),
                    state: stateOf(row),
                    mark: markOf(row),
                  })),
              },
            ];
      })}
      selectedKey={selectedKey}
      onWhole={onWhole}
      onSelect={(next) => {
        const row = rows.find((item) => siteKey(item) === next);
        if (row) onSelect(row);
      }}
      onHover={onHover}
    />
  );
};
