import { readCadMonolithSheets, type CadProjectSummaryRead } from '@quantor/api-client';
import type { QueryClient } from '@tanstack/react-query';

import { resolveSheetPosition } from './building3d-queries';
import { cadPipelineKey, fetchCadPipeline } from './pipeline-queries';
import { nextUnreviewed } from './sheet-results';
import { mergedSheetState, type SheetState } from './sheet-state';
import { workspaceCadHref } from './workspace-url';

/** Документы с непроверенными листами - в том порядке, в каком они стоят в списке на странице. */
export const reviewDocumentIds = (
  summary: Pick<CadProjectSummaryRead, 'documents'>,
  listOrder: readonly string[],
): readonly string[] => {
  const waiting = (summary.documents ?? [])
    .filter((document) => (document.sheets_review ?? 0) > 0)
    .map((document) => document.document_id);
  const place = (id: string): number => {
    const at = listOrder.indexOf(id);
    return at < 0 ? listOrder.length : at;
  };
  return [...waiting].sort((a, b) => place(a) - place(b));
};

/** Листы ревизии с масками КР и их состояние. Масок у ревизии может не быть вовсе - это не ошибка. */
const maskStates = async (
  projectId: string,
  revisionId: string,
): Promise<ReadonlyMap<number, SheetState>> => {
  try {
    const { data } = await readCadMonolithSheets({
      throwOnError: true,
      path: { project_id: projectId, revision_id: revisionId },
    });
    return new Map(
      data.sheets
        .filter((sheet) => sheet.has_masks)
        .map((sheet) => [sheet.page_index - 1, mergedSheetState(null, sheet, false)]),
    );
  } catch {
    return new Map();
  }
};

/**
 * Адрес следующего непроверенного листа. Ревизии читаются по одной, пока не найдётся вид с DXF без
 * одобрения (то же правило, что у кнопки одобрения в рабочей области). Листы, ждущие проверки по
 * другой причине (маски КР, порог качества, трассы), открываются по листу или по ревизии.
 * `null` - ревизий нет.
 */
export const findNextReviewHref = async (
  client: QueryClient,
  projectId: string,
  revisionIds: readonly string[],
): Promise<string | null> => {
  const sheetHref = async (
    revision: string,
    pageIndex: number,
    job: string | null,
    view: number | null,
  ): Promise<string> =>
    workspaceCadHref(projectId, {
      revision,
      position: await resolveSheetPosition(client, revision, pageIndex),
      job,
      view,
    });

  let held: { readonly revision: string; readonly pageIndex: number } | null = null;
  for (const revision of revisionIds) {
    const pipeline = await client.fetchQuery({
      queryKey: cadPipelineKey(projectId, revision),
      queryFn: () => fetchCadPipeline(projectId, revision),
      staleTime: 0,
    });
    const masks = await maskStates(projectId, revision);
    // На листе с масками КР решают по маскам, одобрять его вид CAD не нужно. Состояние - серверное:
    // у недосчитанного листа вид с DXF есть, но проверять его ещё рано.
    const waiting = pipeline.sheets.filter(
      (sheet) => sheet.state === 'review' && !masks.has(sheet.page_index),
    );
    const target = nextUnreviewed(waiting, { pageIndex: -1, view: -1 });
    if (target) {
      return sheetHref(
        revision,
        target.pageIndex,
        target.named ? target.jobId : null,
        target.named ? target.view : null,
      );
    }
    const pages = [
      ...waiting.map((sheet) => sheet.page_index),
      ...[...masks].filter(([, state]) => state === 'review').map(([page]) => page),
    ];
    if (!held && pages.length > 0) held = { revision, pageIndex: Math.min(...pages) };
  }
  if (held) return sheetHref(held.revision, held.pageIndex, null, null);
  const first = revisionIds[0];
  return first
    ? workspaceCadHref(projectId, { revision: first, position: null, job: null, view: null })
    : null;
};
