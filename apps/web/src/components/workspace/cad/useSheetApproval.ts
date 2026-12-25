'use client';

import type { CadPipelineSheetRead } from '@quantor/api-client';
import { useEffect, useMemo, useRef, useState } from 'react';

import { mepErrorText, openRemarksBlock } from '@/lib/cad/mep-gates';
import { useApproveCadView } from '@/lib/cad/mep-queries';
import { isReviewed, nextUnreviewed, type IReviewTarget } from '@/lib/cad/sheet-results';
import type { ICadViewParams } from '@/lib/cad/view-queries';

import type { IWorkspaceSheetApproval } from './types';

/** Без вида запрос не отправляется, но хуку мутации нужны параметры. */
const NO_VIEW: ICadViewParams = {
  projectId: '',
  revisionId: '',
  jobId: '',
  attempt: 0,
  pageIndex: 0,
  view: 0,
};

/** Куда перейти: лист, вид и задание вида. */
export type SheetApprovalTarget = Pick<IReviewTarget, 'pageIndex' | 'view' | 'jobId' | 'named'>;

interface IInput {
  /** Листы ревизии из конвейера, без листов КР: у них своя приёмка масок. */
  readonly sheets: readonly CadPipelineSheetRead[];
  /** Показанный вид и попытка; `null` - вида нет или решать здесь нечего. */
  readonly params: ICadViewParams | null;
  readonly onOpen: (target: SheetApprovalTarget) => void;
  readonly onOpenRemarks: () => void;
}

/** Вид именно этого прогона этой ревизии: одинаковые номера листов есть в каждом документе. */
const keyOf = (item: Pick<ICadViewParams, 'jobId' | 'pageIndex' | 'view'> | null): string | null =>
  item === null ? null : `${item.jobId}:${item.pageIndex}:${item.view}`;

const labelOf = (row: Pick<CadPipelineSheetRead, 'page_label' | 'page_index'>): string =>
  row.page_label ?? String(row.page_index + 1);

/**
 * Одобрение показанного вида и переход к следующему непроверенному. Правила блокировки и запрос - те
 * же, что у «Одобрить вид» в «Трассах»; состояние вида - из конвейера листа. Переход - только после
 * ответа сервера и только если человек остался на этом виде.
 */
export const useSheetApproval = ({
  sheets,
  params,
  onOpen,
  onOpenRemarks,
}: IInput): IWorkspaceSheetApproval | null => {
  const approve = useApproveCadView(params ?? NO_VIEW);
  const [problem, setProblem] = useState<{ key: string | null; text: string } | null>(null);
  // Что одобрили и куда после этого перешли: пометка видна только на этом месте.
  const [done, setDone] = useState<{
    label: string;
    from: SheetApprovalTarget;
    at: string | null;
  } | null>(null);

  const currentKey = keyOf(params);
  // Пока шёл запрос, человек мог уйти с вида или открыть вкладки: переход берёт свежий адрес.
  const latest = useRef({ key: currentKey, onOpen });
  useEffect(() => {
    latest.current = { key: currentKey, onOpen };
  });

  const row = params ? sheets.find((item) => item.page_index === params.pageIndex) : undefined;
  const view = row?.views.find((item) => item.view === params?.view);
  // Ответ конвейера отстаёт от решения: только что одобренный вид следующим не предлагаем.
  const doneKey = done === null ? null : keyOf(done.from);
  const next = useMemo(
    () =>
      params === null
        ? null
        : nextUnreviewed(
            sheets.map((item) => ({
              ...item,
              // Вид остаётся в списке: по их числу понятно, нужно ли называть вид в адресе.
              views: item.views.map((candidate) =>
                item.convert !== null &&
                doneKey ===
                  keyOf({
                    jobId: item.convert.job_id,
                    pageIndex: item.page_index,
                    view: candidate.view,
                  })
                  ? { ...candidate, approved: true, open_remarks: 0 }
                  : candidate,
              ),
            })),
            { pageIndex: params.pageIndex, view: params.view },
          ),
    [sheets, params, doneKey],
  );

  // Прежний прогон, открытый по ссылке, не одобряют: решение относится к показываемому заданию листа.
  if (params === null || !row || !view?.has_dxf || row.convert?.job_id !== params.jobId)
    return null;

  const named = row.views.length > 1;
  const openRemarks = view.open_remarks ?? 0;
  // Замечание, поставленное после одобрения, решают в «Замечаниях»; повторно одобрять нечего.
  const block = openRemarksBlock(openRemarks);

  return {
    reviewed: isReviewed(view),
    nextLabel:
      next === null
        ? null
        : next.sameSheet
          ? `вид ${next.view}`
          : `лист ${next.pageLabel ?? next.pageIndex + 1}`,
    block,
    hasOpenRemarks: openRemarks > 0,
    pending: approve.isPending,
    error: problem?.key === currentKey ? problem.text : null,
    justApproved: done !== null && done.at === currentKey ? done.label : null,
    onApprove: () => {
      if (approve.isPending) return;
      setProblem(null);
      setDone(null);
      const from: SheetApprovalTarget = {
        pageIndex: params.pageIndex,
        view: params.view,
        jobId: params.jobId,
        named,
      };
      approve.mutate(
        {},
        {
          onSuccess: () => {
            if (next === null || latest.current.key !== currentKey) return;
            const label = `Лист ${labelOf(row)}${named ? `, вид ${params.view}` : ''}`;
            setDone({ label, from, at: keyOf(next) });
            latest.current.onOpen(next);
          },
          onError: (error) => setProblem({ key: currentKey, text: mepErrorText(error) }),
        },
      );
    },
    onNext: () => {
      if (next !== null) onOpen(next);
    },
    onBack: () => {
      if (done === null) return;
      setDone(null);
      onOpen(done.from);
    },
    onOpenRemarks,
  };
};
