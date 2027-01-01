'use client';
import type { CadMonolithSheetRead } from '@quantor/api-client';
import { useQueryClient } from '@tanstack/react-query';
import { useState, useMemo } from 'react';
import { resolveSheetPosition } from '@/lib/cad/building3d-queries';
import { nextReviewSheet, reviewScope, reviewSheets } from '@/lib/cad/ifc-review-queue';
import { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { guideReturn } from '@/lib/cad/workspace-url';
import { useMounted } from '@/lib/use-mounted';
import type { useSheetScreen } from './useSheetScreen';

export function useGuideQueue(
  projectId: string,
  screen: ReturnType<typeof useSheetScreen>,
  sheet: CadMonolithSheetRead,
  snapshot?: string,
) {
  const client = useQueryClient();
  const active = useMounted();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const query = useBuildingMasks(projectId, true);
  const rows = useMemo(() => reviewSheets(query.data?.sources ?? []), [query.data]);
  const current = rows.find(
    (r) =>
      r.revision_id === sheet.revision_id &&
      r.sheet.id === sheet.id &&
      r.sheet.page_index === sheet.page_index &&
      r.source.job_id === snapshot,
  );
  // Для старой публикации переходы остаются внутри открытой ревизии.
  const { searchParams, setQuery, approval } = screen;
  const origin = guideReturn(projectId, searchParams.get('from'));
  const scope = useMemo(() => reviewScope(rows, origin, projectId), [rows, origin, projectId]);
  const next = current ? nextReviewSheet(scope, current) : null;
  const at = typeof window === 'undefined' ? '' : window.location.href;
  const advance = () => {
    if (!next || !active.current || window.location.href !== at || loading) return;
    setLoading(true);
    setError('');
    void resolveSheetPosition(client, next.revision_id, next.page_index, true)
      .then((position) => {
        if (!active.current || window.location.href !== at) return;
        // При входе по прямой ссылке даже после нескольких томов возвращаем на исходный лист.
        const original = new URL(at);
        for (const k of ['guide', 'from', 'frameIndex', 'frameVersion'])
          original.searchParams.delete(k);
        const from = origin ?? guideReturn(projectId, original.pathname + original.search);
        setQuery({
          revision: next.revision_id,
          page: String(position),
          job: null,
          view: null,
          region: null,
          remark: null,
          frameIndex: null,
          frameVersion: null,
          from,
          ...(next.revision_id !== sheet.revision_id ? { tabs: null } : {}),
        });
      })
      .catch(() => {
        if (active.current) setError('Следующий лист недоступен. Обновите очередь и повторите.');
      })
      .finally(() => {
        if (active.current) setLoading(false);
      });
  };
  const label = next
    ? 'лист ' +
      next.sheet.page_index +
      (next.revision_id !== sheet.revision_id ? ' · ' + next.file : '')
    : null;
  return {
    file: current?.file,
    loading,
    error,
    next: current ? label : approval?.nextLabel,
    onNext: current ? advance : approval?.onNext,
    after: current ? advance : undefined,
    progress: current
      ? {
          accepted: rows.filter((r) =>
            r === current ? sheet.mask_status === 'approved' : r.state === 'approved',
          ).length,
          total: rows.length,
        }
      : null,
  };
}
