import type {
  CadDraftHeightsRead,
  CadMaskSiteRead,
  CadMonolithSheetRead,
  CadSiteLevelRead,
} from '@quantor/api-client';

import { siteKey } from './mask-site';
import { reviewGroups, type ReviewPriority } from './review-groups';

export function sheetPriority(sheet: CadMonolithSheetRead): ReviewPriority {
  if (!sheet.scale_confirmed || !sheet.has_axes) return 0;
  if (!sheet.has_masks || !sheet.has_mask_3d) return 1;
  if (sheet.counts.unresolved_zone) return 2;
  if (sheet.counts.shaft_review) return 3;
  if (sheet.counts.perimeter_review) return 4;
  if (sheet.qa_notes.length || sheet.counts.review || sheet.counts.frame || sheet.counts.stairs)
    return 5;
  return 6;
}

export function siteReviewGroups(
  site: CadMaskSiteRead,
  heights?: CadDraftHeightsRead | null,
  trial = false,
) {
  return reviewGroups(
    site.levels.flatMap((row) => {
      const key = siteKey(row);
      const state = heights?.levels[key];
      const proof = row.height_evidence;
      const walls = row.vertical_view && site.views[row.vertical_view]?.verticals_m;
      const slab = site.views[row.slab_view]?.slabs_m;
      const height = row.vertical_top_mm === null ? null : row.vertical_top_mm - row.top_mm;
      const detail = [
        `плита ${row.thickness_mm === null ? '?' : row.thickness_mm} мм`,
        row.vertical_view && `стены и колонны ${height ?? '?'} мм`,
        proof && `разрез: ${proof.pages.join(', ') || 'лист не указан'}`,
        proof?.clear_mm.length && `в свету: ${proof.clear_mm.join(', ')} мм`,
        state?.manual && 'введено вручную',
        state &&
          Object.keys(state.parts_mm).length > 0 &&
          `по контурам: ${Object.keys(state.parts_mm).length}`,
      ]
        .filter(Boolean)
        .join(' · ');
      const finding = (
        priority: ReviewPriority,
        cause: string,
        type: string,
        footprint: unknown,
        id = '',
      ) => ({
        item: { row, id, detail, type },
        priority,
        cause,
        // Геометрия уже привязана к общей системе сборки. Без привязки — только одиночные узлы.
        context: [
          row.grid,
          row.zone,
          row.vertical_zone,
          type,
          row.grid && !row.separate && Array.isArray(footprint) && footprint.length
            ? footprint
            : [key, id],
          proof?.pages,
          proof?.matched,
          proof && proof.next_top_mm - row.top_mm,
          state?.source,
        ],
        variant: JSON.stringify([
          detail,
          row.note,
          proof?.notes,
          proof?.clear_mm,
          state?.parts_mm,
          state?.manual,
        ]),
      });
      const issues: ReturnType<typeof finding>[] = [];
      if (!row.grid) issues.push(finding(0, 'Уточнить сетку корпуса', 'grid', null));
      if (!slab?.length || (row.vertical_view && !walls?.length)) {
        issues.push(finding(1, 'Проверить комплектность уровня', 'level', null));
      }
      if (proof && state?.next_top_mm != null && proof.next_top_mm !== state.next_top_mm) {
        issues.push(finding(1, 'Следующая отметка не совпадает с разрезом', 'level', slab));
      }
      if (row.thickness_mm === null && slab?.length) {
        issues.push(finding(2, 'Проверить толщину плиты', 'slab', slab));
      }
      if (walls?.length) {
        if (
          proof &&
          (!proof.matched || (height !== null && proof.clear_mm.some((h) => h !== height)))
        ) {
          issues.push(finding(2, 'Сверить высоту с разрезом', 'vertical', walls));
        } else if (height === null && Object.keys(state?.parts_mm ?? {}).length < walls.length) {
          issues.push(finding(2, 'Не задана высота стен и колонн', 'vertical', walls));
        }
      }
      if (trial && row.vertical_view) {
        for (const support of site.trial?.views[row.vertical_view]?.supports ?? []) {
          if (support.kind === 'unresolved') {
            issues.push(
              finding(
                3,
                'Спорная опора',
                'support',
                support.parts_m.length ? support.parts_m : null,
                support.id,
              ),
            );
          }
        }
      }
      if (!issues.length)
        issues.push(finding(row.note ? 5 : 6, row.note || 'Выборочная сверка', 'level', slab));
      return issues;
    }),
  );
}

export type SiteReviewGroup = ReturnType<typeof siteReviewGroups>[number];
export type LevelSelection = (level: CadSiteLevelRead, supportId?: string) => void;
