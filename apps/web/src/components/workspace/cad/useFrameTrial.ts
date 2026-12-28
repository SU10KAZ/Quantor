import type { CadMonolithSheetMasksRead, CadMonolithSheetRead } from '@quantor/api-client';
import { useLayoutEffect, useMemo, useRef, useState } from 'react';

import { useCadFrameReview } from '@/lib/cad/monolith-queries';
import { frameProposal, readProposals, reviewEntries, type FrameMode } from './frame-proposal';
import type { ReviewPaintData } from './mask-comparison';

export interface FrameTrialControls {
  mode: FrameMode;
  message?: string;
  pending: boolean;
  hole?: boolean;
  risks?: ReturnType<typeof frameProposal>['risks'];
  serverRisks?: ReturnType<typeof frameProposal>['risks'];
  serverMessage?: string;
  hold?: string;
  local: boolean;
  stopped: boolean;
  resume?: () => void;
  launch?: () => void;
  refresh?: () => void;
  open: (file: File | null) => void;
  show: (mode: FrameMode) => void;
}

function reviewMessage({ query, start }: ReturnType<typeof useCadFrameReview>, message?: string) {
  if (query.isError) return 'Не удалось получить результат построения контуров.';
  if (start.isPending) return 'Запускаем построение контуров…';
  switch (query.data?.status) {
    case 'idle':
      return start.isError
        ? 'Не удалось запустить построение контуров. Обновите данные листа.'
        : 'Контуры по замечаниям листа ещё не строились.';
    case 'queued':
      return 'Построение контуров в очереди.';
    case 'running':
      return 'Проверяем границы по PDF…';
    case 'failed':
      return 'Не удалось построить вариант. Сверьте границы по PDF.';
    case 'unavailable':
      return 'Построить контуры по замечаниям для этого листа нельзя.';
    case 'ready':
      return message;
    default:
      return 'Проверяем наличие варианта…';
  }
}

/** Файл живёт до смены версии листа. Запоздалое чтение не возвращает примерку. */
export function useFrameTrial(
  projectId: string,
  key: string,
  index: number | undefined,
  sheet: CadMonolithSheetRead | null,
  masks: CadMonolithSheetMasksRead | undefined,
  pdf: string | undefined,
  publication: string | undefined,
): { controls?: FrameTrialControls; paint?: ReviewPaintData['frameTrial'] } {
  const [file, setFile] = useState<{
    key: string;
    entries?: Awaited<ReturnType<typeof readProposals>>;
    loadingIndex?: number;
  }>();
  const [choice, choose] = useState<{ target: object; mode: FrameMode }>();
  const [closed, setClosed] = useState<object>();
  const frame = index === undefined ? undefined : sheet?.review_frames?.[index];
  const target = useMemo(() => ({ key, index }), [key, index]);
  const stopped = closed === target;
  if (closed && !stopped) setClosed(undefined);
  const local = file?.key === key;
  const eligible = !!(
    frame &&
    !frame.resolved &&
    publication &&
    frame.snapshot_id === publication &&
    pdf &&
    sheet &&
    masks &&
    sheet.revision_id === masks.revision_id &&
    sheet.page_index === masks.page_index
  );
  const review = useCadFrameReview(projectId, sheet, key, eligible);
  const { query, start } = review;
  const result = useMemo(() => {
    if (
      !eligible ||
      !frame ||
      !sheet ||
      !masks ||
      !pdf ||
      !publication ||
      index === undefined ||
      query.data?.status !== 'ready'
    )
      return;
    const entries = reviewEntries(
      query.data,
      masks,
      sheet.review_frames ?? [],
      pdf,
      publication,
      sheet.updated_at,
    );
    if (!entries)
      return { trial: { message: 'Не удалось подтвердить результат для текущей версии листа.' } };
    const hold = query.data.holds.find((h) => h.index === index);
    if (hold) return { hold: hold.reason };
    return {
      trial: frameProposal(entries, masks, frame, index, pdf, publication, sheet.updated_at),
    };
  }, [eligible, frame, sheet, masks, pdf, publication, index, query.data]);
  const server = result?.trial;
  const localTrial = useMemo(() => {
    if (
      index === undefined ||
      !sheet ||
      !masks ||
      !frame ||
      !pdf ||
      !publication ||
      sheet.revision_id !== masks.revision_id ||
      sheet.page_index !== masks.page_index
    )
      return;
    return frameProposal(
      local ? file.entries : undefined,
      masks,
      frame,
      index,
      pdf,
      publication,
      sheet.updated_at,
    );
  }, [local, file, index, sheet, masks, frame, pdf, publication]);
  // Пока выбран файл, даже при ошибке чтения не подменяем его результатом сервера.
  const trial = !local && !stopped && !query.isError && server?.original ? server : localTrial;
  if (
    file &&
    (file.key !== key || (file.loadingIndex !== undefined && index !== file.loadingIndex))
  )
    setFile(undefined);
  if (choice && choice.target !== trial) choose(undefined);
  const request = useRef(0);
  const active = useRef<object | null>(null);
  useLayoutEffect(() => {
    active.current = target;
    return () => {
      active.current = null;
    };
  }, [target]);
  const mode = choice && choice.target === trial ? choice.mode : 'before';
  const paint = useMemo(
    () => trial?.original && { original: trial.original, candidate: trial.candidate, mode },
    [trial, mode],
  );
  if (!trial || !sheet || !publication) return {};
  const status = query.data?.status;
  const canLaunch =
    eligible &&
    status === 'idle' &&
    !query.isError &&
    !query.isFetching &&
    !start.isPending &&
    !start.isError;
  const canRefresh =
    eligible &&
    (query.isError || start.isError || status === 'failed' || server?.message) &&
    !query.isFetching;
  return {
    paint,
    controls: {
      mode,
      hole: trial.original?.element_class === 'slab_hole',
      risks: trial.risks,
      serverRisks: server?.risks,
      serverMessage: eligible ? reviewMessage(review, server?.message) : undefined,
      hold: result?.hold,
      stopped,
      local,
      launch: canLaunch
        ? () => {
            if (active.current === target)
              review.launch({ snapshot_id: publication, expected_updated_at: sheet.updated_at });
          }
        : undefined,
      refresh: canRefresh
        ? () => {
            if (active.current === target) review.refresh();
          }
        : undefined,
      resume:
        server?.original && !query.isError && (local || stopped)
          ? () => {
              if (active.current !== target) return;
              request.current++;
              setFile(undefined);
              choose(undefined);
              setClosed(undefined);
            }
          : undefined,
      message: trial.message,
      pending: file?.loadingIndex !== undefined,
      show: (mode) => {
        if (active.current === target && trial.original) choose({ target: trial, mode });
      },
      open: (input) => {
        if (active.current !== target) return;
        const id = ++request.current;
        choose(undefined);
        setClosed(input ? undefined : target);
        if (!input) {
          setFile(undefined);
          return;
        }
        setFile({ key, loadingIndex: index });
        void readProposals(input).then((entries) => {
          if (active.current === target && request.current === id) setFile({ key, entries });
        });
      },
    },
  };
}
