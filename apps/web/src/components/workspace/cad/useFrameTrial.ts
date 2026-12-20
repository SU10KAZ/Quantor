import type { CadMonolithSheetMasksRead, CadMonolithSheetRead } from '@quantor/api-client';
import { useLayoutEffect, useMemo, useRef, useState } from 'react';

import { frameProposal, readProposals, type FrameMode } from './frame-proposal';
import type { ReviewPaintData } from './mask-comparison';

export interface FrameTrialControls {
  mode: FrameMode;
  message?: string;
  pending: boolean;
  hole?: boolean;
  risks?: ReturnType<typeof frameProposal>['risks'];
  open: (file: File | null) => void;
  show: (mode: FrameMode) => void;
}

/** Файл живёт до смены версии листа. Запоздалое чтение не возвращает примерку. */
export function useFrameTrial(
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
  const frame = index === undefined ? undefined : sheet?.review_frames?.[index];
  const entries = file?.key === key ? file.entries : undefined;
  const trial = useMemo(() => {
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
    return frameProposal(entries, masks, frame, index, pdf, publication, sheet.updated_at);
  }, [entries, index, sheet, masks, frame, pdf, publication]);
  if (
    file &&
    (file.key !== key || (file.loadingIndex !== undefined && index !== file.loadingIndex))
  )
    setFile(undefined);
  if (choice && choice.target !== trial) choose(undefined);
  const request = useRef(0);
  useLayoutEffect(
    () => () => {
      request.current++;
    },
    [key, index],
  );
  const mode = choice && choice.target === trial ? choice.mode : 'before';
  const paint = useMemo(
    () => trial?.original && { original: trial.original, candidate: trial.candidate, mode },
    [trial, mode],
  );
  if (!trial) return {};
  return {
    paint,
    controls: {
      mode,
      hole: trial.original?.element_class === 'slab_hole',
      risks: trial.risks,
      message: trial.message,
      pending: file?.loadingIndex !== undefined,
      show: (mode) => choose({ target: trial, mode }),
      open: (input) => {
        const id = ++request.current;
        choose(undefined);
        if (!input) {
          setFile(undefined);
          return;
        }
        setFile({ key, loadingIndex: index });
        void readProposals(input).then((entries) => {
          if (request.current === id) setFile({ key, entries });
        });
      },
    },
  };
}
