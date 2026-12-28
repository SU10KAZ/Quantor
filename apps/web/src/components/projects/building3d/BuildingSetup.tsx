import type { CadBuilding3dGroupRead } from '@quantor/api-client';
import type { FC } from 'react';

import { BuildingGroupPlacement } from './BuildingGroupPlacement';

/** Корпуса, у которых есть что сказать о посадке: не поставлен на объект или привязан вручную. */
export const groupsToSetUp = (
  groups: readonly CadBuilding3dGroupRead[],
): readonly CadBuilding3dGroupRead[] =>
  groups.filter(({ placement }) => placement === 'none' || placement === 'manual');

interface IBuildingSetupProps {
  readonly projectId: string;
  readonly groups: readonly CadBuilding3dGroupRead[];
  /** Причины видны всем, кнопки - с правом записи в CAD. */
  readonly canEdit: boolean;
  readonly onPin: (group: CadBuilding3dGroupRead) => void;
}

/** «Настроить модель»: место корпусов на объекте и ручная привязка по двум точкам. */
export const BuildingSetup: FC<IBuildingSetupProps> = ({ projectId, groups, canEdit, onPin }) => (
  <div className="divide-y divide-border">
    {groupsToSetUp(groups).map((group) => (
      <section key={group.key} aria-label={group.label}>
        <h3 className="px-[var(--s-4)] pt-[var(--s-4)] pb-[var(--s-1)] text-sm font-medium">
          {group.label}
        </h3>
        <BuildingGroupPlacement
          projectId={projectId}
          group={group}
          canEdit={canEdit}
          onPin={onPin}
        />
      </section>
    ))}
  </div>
);
