import type { CadBuilding3dGroupRead } from '@quantor/api-client';
import type { FC } from 'react';

import { ALL_GROUPS_KEY } from '@/lib/cad/building-viewer-layout';

import { modelSelect } from './model-select';

interface IBuildingGroupSelectProps {
  readonly groups: readonly CadBuilding3dGroupRead[];
  /** Выбранная группа или `all` («Весь объект»). */
  readonly value: string;
  readonly onChange: (key: string) => void;
}

/** Выбор корпуса; корпус один - выбирать нечего. */
export const BuildingGroupSelect: FC<IBuildingGroupSelectProps> = ({ groups, value, onChange }) =>
  groups.length > 1 && (
    <select
      aria-label="Корпус"
      value={value}
      onChange={(event) => onChange(event.target.value)}
      className={`${modelSelect} w-full`}
    >
      <option value={ALL_GROUPS_KEY}>Весь объект</option>
      {groups.map((group) => (
        <option key={group.key} value={group.key}>
          {`${group.label} · ${group.floor_count} эт.`}
        </option>
      ))}
    </select>
  );
