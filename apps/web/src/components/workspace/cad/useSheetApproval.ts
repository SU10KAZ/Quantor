'use client';

import type { CadMonolithSheetRead, CadPipelineSheetRead } from '@quantor/api-client';
import { useEffect, useMemo, useRef, useState } from 'react';

import { reviewState } from '@/lib/cad/manual-mask-review';
import { mepErrorText, openRemarksBlock } from '@/lib/cad/mep-gates';
import { useApproveCadView } from '@/lib/cad/mep-queries';
import { MASK_VIEW, maskJobId, nextInQueue, reviewQueue } from '@/lib/cad/review-queue';
import { isReviewed, type IReviewTarget } from '@/lib/cad/sheet-results';
import type { ICadViewParams } from '@/lib/cad/view-queries';

import { closedByApproval, MASK_APPROVAL_HINT, maskApprovalBlock } from './mask-approval';
import type { IWorkspaceCadMonolith, IWorkspaceSheetApproval } from './types';

/** Без вида запрос не отправляется, но хуку мутации нужны параметры. */
const NO_VIEW: ICadViewParams = {
  projectId: '',
  revisionId: '',
  jobId: '',
  attempt: 0,
  pageIndex: 0,
  view: 0,
};

const NO_MASKS: ReadonlyMap<number, CadMonolithSheetRead> = new Map();

/** Куда перейти: лист, вид и задание вида. У листа КР вида и задания нет (`named` - `false`). */
export type SheetApprovalTarget = Pick<IReviewTarget, 'pageIndex' | 'view' | 'jobId' | 'named'>;

interface IInput {
  /** Листы ревизии из конвейера. */
  readonly sheets: readonly CadPipelineSheetRead[];
  /** Строки КР ревизии по индексу страницы. */
  readonly masks?: ReadonlyMap<number, CadMonolithSheetRead>;
  /** Контуры КР открытого листа: если они есть, решение - по ним, а не по виду. */
  readonly mask?: IWorkspaceCadMonolith | null;
  readonly volumeRunning?: boolean;
  readonly publication?: string;
  /** Листы ревизии: подписи листов, которых в конвейере нет. */
  readonly pages?: readonly { readonly page_index: number; readonly page_label: string | null }[];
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
 * Приёмка открытого листа и переход к следующему непроверенному, АР и КР в одной очереди. Правила и
 * запросы у них свои: вид АР - как «Одобрить вид» в «Трассах», лист КР - после сверки контуров.
 * Переход - только после ответа сервера и только если человек остался на этом листе.
 */
export const useSheetApproval = ({
  sheets,
  masks = NO_MASKS,
  mask = null,
  volumeRunning = false,
  publication,
  pages,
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

  const maskSheet = mask?.sheet.has_masks ? mask.sheet : null;
  const maskJob = maskSheet && maskJobId(maskSheet);
  const pageIndex = maskSheet ? maskSheet.page_index - 1 : (params?.pageIndex ?? null);
  const view = maskSheet ? MASK_VIEW : (params?.view ?? null);
  const jobId = maskJob ?? params?.jobId ?? null;
  const current =
    pageIndex === null || view === null || jobId === null ? null : { pageIndex, view, jobId };
  const currentKey = keyOf(current);
  // Пока шёл запрос, человек мог уйти с листа или открыть вкладки: переход берёт свежий адрес.
  const latest = useRef({ key: currentKey, onOpen });
  useEffect(() => {
    latest.current = { key: currentKey, onOpen };
  });

  const queue = useMemo(
    () =>
      pageIndex === null
        ? null
        : reviewQueue({
            sheets,
            masks,
            volumeRunning,
            publication,
            labelOf: (page) => pages?.find((item) => item.page_index === page)?.page_label ?? null,
            currentPage: pageIndex,
          }),
    [sheets, masks, volumeRunning, publication, pages, pageIndex],
  );
  if (current === null || queue === null) return null;
  // Ответ сервера отстаёт от решения: только что принятое следующим не предлагаем.
  const next = nextInQueue(queue, current, done?.from ?? null);

  /** Решение принято: пометка и переход, если человек остался на этом листе. */
  const advance = (label: string, from: SheetApprovalTarget) => {
    if (next === null || latest.current.key !== currentKey) return;
    setDone({ label, from, at: keyOf(next) });
    latest.current.onOpen(next);
  };
  const common = {
    nextLabel:
      next === null
        ? null
        : next.sameSheet
          ? `вид ${next.view}`
          : `лист ${next.pageLabel ?? next.pageIndex + 1}`,
    justApproved: done !== null && done.at === currentKey ? done.label : null,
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

  if (mask && maskSheet) {
    const block = maskApprovalBlock(mask);
    const drafting = !!mask.review?.drawing || !!mask.review?.draft;
    const label =
      sheets.find((item) => item.page_index === current.pageIndex)?.page_label ??
      pages?.find((item) => item.page_index === current.pageIndex)?.page_label ??
      maskSheet.page_index;
    return {
      ...common,
      byMask: true,
      reviewed: maskSheet.mask_status === 'approved',
      block,
      // Замечания листа КР приёмке не мешают: она их закрывает.
      hasOpenRemarks: false,
      closes: closedByApproval(maskSheet),
      hint: MASK_APPROVAL_HINT,
      canSkip: !drafting && reviewState(maskSheet, publication) === 'returned',
      pending: mask.updating,
      error: problem?.key === currentKey ? mask.updateError : null,
      onApprove: (afterMask) => {
        if (mask.updating || block !== null) return;
        // Текст отказа живёт у листа, здесь - только то, что решали отсюда.
        setProblem({ key: currentKey, text: '' });
        setDone(null);
        const after = afterMask ?? (() => advance(`Лист ${label}`, { ...current, named: false }));
        if (mask.review) mask.review.accept(after);
        else mask.onSetStatus('approved', after);
      },
    };
  }

  // Прежний прогон, открытый по ссылке, не одобряют: решение относится к показываемому заданию листа.
  const row = sheets.find((item) => item.page_index === current.pageIndex);
  const shown = row?.views.find((item) => item.view === current.view);
  if (
    params === null ||
    masks.get(current.pageIndex)?.has_masks ||
    !row ||
    !shown?.has_dxf ||
    row.convert?.job_id !== current.jobId ||
    // Сервер принимает вид только по успешному расчёту; конструкции, зоны и трассы ему не важны.
    row.convert.status !== 'succeeded'
  )
    return null;

  const named = row.views.length > 1;
  const openRemarks = shown.open_remarks ?? 0;

  return {
    ...common,
    reviewed: isReviewed(shown),
    // Замечание, поставленное после одобрения, решают в «Замечаниях»; повторно одобрять нечего.
    block: openRemarksBlock(openRemarks),
    hasOpenRemarks: openRemarks > 0,
    pending: approve.isPending,
    error: problem?.key === currentKey ? problem.text : null,
    onApprove: () => {
      if (approve.isPending) return;
      setProblem(null);
      setDone(null);
      approve.mutate(
        {},
        {
          onSuccess: () =>
            advance(`Лист ${labelOf(row)}${named ? `, вид ${current.view}` : ''}`, {
              ...current,
              named,
            }),
          onError: (error) => setProblem({ key: currentKey, text: mepErrorText(error) }),
        },
      );
    },
  };
};
