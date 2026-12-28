'use client';

import type { VorObjectSourceRead } from '@quantor/api-client';

import { sheetPosition } from '@/lib/cad/workspace-url';
import { useSheets } from '@/lib/queries';
import { sheetHref } from '@/lib/vor-fill/sheet-links';

/**
 * Адрес листа с выбранной группой конструкций. Позиция - по списку листов ревизии (запрос общий на
 * ревизию), без него - индекс страницы + 1.
 */
export const useSheetHref = (
  projectId: string,
  source: VorObjectSourceRead,
  groupKey: string | null,
): string => {
  const sheets = useSheets(source.revision_id);
  const position =
    sheetPosition(sheets.data?.items ?? [], source.page_index) ?? source.page_index + 1;
  return sheetHref(projectId, source, position, groupKey);
};
