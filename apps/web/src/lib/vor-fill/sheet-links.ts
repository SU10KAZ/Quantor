import type { VorObjectSourceRead } from '@quantor/api-client';

import { workspaceCadHref } from '@/lib/cad/workspace-url';

/** Ссылки «лист …» из ВОР и «Объёмов» на рабочую область с выбранной группой. */

/** Лист-источник; у подземной части вида нет (`null`), с листом CAD той же страницы ключ не совпадёт. */
export const sheetKey = (source: VorObjectSourceRead): string =>
  `${source.revision_id}:${source.page_index}:${source.view}`;

/** Раздел правой панели под группу: у остальных, кроме конструкций, открывается их вкладка. */
export const sideForGroup = (groupKey: string): string => {
  if (groupKey.startsWith('finish|')) return 'zones';
  if (groupKey.startsWith('roof|')) return 'roof';
  return groupKey.startsWith('wet|') ? 'wet' : 'constructions';
};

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

const UNDERGROUND = 'underground|';

/** Лист без вида и задания CAD - всегда подземная часть, даже когда группа не нашлась. */
const isUnderground = (source: VorObjectSourceRead, groupKey: string | null): boolean =>
  groupKey?.startsWith(UNDERGROUND) ?? source.view === null;

/** Страница «Подземная гидроизоляция»: раздел вида участка и открытый лист (`page` - с 1). */
export const undergroundHref = (
  projectId: string,
  target: { readonly kind?: string; readonly revision: string; readonly pageIndex: number },
): string => {
  const params = new URLSearchParams();
  if (target.kind) params.set('kind', target.kind);
  params.set('revision', target.revision);
  params.set('page', String(target.pageIndex + 1));
  return `/projects/${projectId}/underground?${params.toString()}`;
};

/**
 * `position` - позиция листа в ревизии с 1 (`sheetPosition`). Подземная часть вводится не на листе, а
 * на своей странице: ключ `underground|<вид>|<хеш>` ведёт туда.
 */
export const sheetHref = (
  projectId: string,
  source: VorObjectSourceRead,
  position: number,
  groupKey: string | null,
): string =>
  isUnderground(source, groupKey)
    ? undergroundHref(projectId, {
        kind: groupKey?.split('|')[1],
        revision: source.revision_id,
        pageIndex: source.page_index,
      })
    : workspaceCadHref(projectId, {
        revision: source.revision_id,
        position,
        job: source.job_id,
        view: source.view,
        side: groupKey === null ? null : sideForGroup(groupKey),
        group: groupKey,
      });
