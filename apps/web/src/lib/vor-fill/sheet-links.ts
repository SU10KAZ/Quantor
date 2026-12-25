import type { VorObjectSourceRead } from '@quantor/api-client';

import { workspaceCadHref } from '@/lib/cad/workspace-url';

/** Ссылки «лист …» из ВОР и «Объёмов» на рабочую область с выбранной группой. */

export const sheetKey = (source: VorObjectSourceRead): string =>
  `${source.revision_id}:${source.page_index}:${source.view}`;

/** Раздел правой панели под группу: у отделки и кровли выбирать нечего, открывается их вкладка. */
export const sideForGroup = (groupKey: string): string =>
  groupKey.startsWith('finish|')
    ? 'zones'
    : groupKey.startsWith('roof|')
      ? 'roof'
      : 'constructions';

/** Первая из групп позиции, которая есть на этом листе; нет ни одной - `null`. */
export const groupOnSheet = (
  groupKeys: readonly string[],
  objects: readonly {
    readonly group_key: string;
    readonly sources: readonly VorObjectSourceRead[];
  }[],
  source: VorObjectSourceRead,
): string | null => {
  const wanted = sheetKey(source);
  return (
    groupKeys.find((key) =>
      objects.some(
        (object) =>
          object.group_key === key && object.sources.some((item) => sheetKey(item) === wanted),
      ),
    ) ?? null
  );
};

/** `position` - позиция листа в ревизии с 1 (`sheetPosition`). */
export const sheetHref = (
  projectId: string,
  source: VorObjectSourceRead,
  position: number,
  groupKey: string | null,
): string =>
  workspaceCadHref(projectId, {
    revision: source.revision_id,
    position,
    job: source.job_id,
    view: source.view,
    side: groupKey === null ? null : sideForGroup(groupKey),
    group: groupKey,
  });
