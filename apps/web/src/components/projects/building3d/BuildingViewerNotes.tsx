'use client';

import type { CadBuilding3dServiceSheetRead, CadBuilding3dWarningRead } from '@quantor/api-client';
import type { FC } from 'react';

import { Disclosure } from './shell/Disclosure';

interface IBuildingViewerNotesProps {
  readonly warnings: readonly CadBuilding3dWarningRead[];
  readonly serviceSheets: readonly CadBuilding3dServiceSheetRead[];
}

const LIST = 'flex flex-col gap-[var(--s-2)] pb-[var(--s-3)] text-xs text-muted';

/**
 * Чего в 3D нет и почему (планы без CAD, листы без высот, не поставленные корпуса) и служебные листы -
 * разрезы и дубли планов, не вошедшие в стопку этажей.
 */
export const BuildingViewerNotes: FC<IBuildingViewerNotesProps> = ({ warnings, serviceSheets }) => {
  if (warnings.length === 0 && serviceSheets.length === 0) return null;
  return (
    <div className="px-[var(--s-5)] py-[var(--s-2)]">
      <Disclosure title={`Не построено, ${warnings.length}`}>
        {warnings.length > 0 && (
          <ul aria-label="Не построено" className={LIST}>
            {warnings.map((warning, index) => (
              <li key={`${warning.code}:${index}`} className="[overflow-wrap:anywhere]">
                {warning.message}
              </li>
            ))}
          </ul>
        )}
        {serviceSheets.length > 0 && (
          <>
            <h3 className="pb-[var(--s-2)] text-xs font-medium text-muted">
              Служебные листы, {serviceSheets.length}: в здание не входят
            </h3>
            <ul aria-label="Служебные листы" className={LIST}>
              {serviceSheets.map((sheet) => (
                <li
                  key={`${sheet.job_id}:${sheet.page_index}:${sheet.view}`}
                  className="[overflow-wrap:anywhere]"
                >
                  {sheet.message}
                </li>
              ))}
            </ul>
          </>
        )}
      </Disclosure>
    </div>
  );
};
