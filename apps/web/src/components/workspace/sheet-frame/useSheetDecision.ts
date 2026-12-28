'use client';

import type { CadPipelineSheetRead } from '@quantor/api-client';

import type { ICadConvertConfirmProps } from '@/components/workspace/cad/CadConvertConfirm';
import { maskCheckBlock, maskStepsLeft } from '@/components/workspace/cad/mask-approval';
import type { IWorkspaceSheetApproval } from '@/components/workspace/cad/types';
import type { IWorkspaceCad } from '@/components/workspace/cad/useWorkspaceCad';
import { reviewState } from '@/lib/cad/manual-mask-review';
import { VOLUME_ONLY_HINT } from '@/lib/cad/sheet-state';
import type { SectionId } from '@/lib/documentSections';
import type { SheetGroup } from '@/lib/sheet-status';

import {
  sheetActionOf,
  sheetProblemOf,
  type ISheetAction,
  type SheetActionKind,
} from './sheet-action';
import type { ISheetNext } from './SheetDecision';
import type { ISheetNote } from './SheetNotes';
import { useSheetCompute } from './useSheetCompute';

interface IDecisionInput {
  /** Лист на экране: не обмер, не правка и не сверка этажа. */
  readonly shown: boolean;
  /** `null` - состояние листа ещё не прочитано. */
  readonly group: SheetGroup | null;
  readonly approval: IWorkspaceSheetApproval | null;
  readonly cad: IWorkspaceCad;
  /** Лист в конвейере: по нему видно, что расчёт у листа уже есть. */
  readonly pipelineSheet: CadPipelineSheetRead | null;
  readonly section: SectionId | null;
  readonly canApprove: boolean;
  /** Роль и экран позволяют запускать расчёт. */
  readonly canCompute: boolean;
  /** Лист строит задание тома КР: по одному его не считают. */
  readonly volumeOnly: boolean;
  /** Данные листа уже в расчётах: расчёт запускают только из «Обработки листа». */
  readonly taken: boolean;
  /** Сверка контуров КР открыта в панели. */
  readonly checking: boolean;
  /** Открыть лист следом; `null` - он последний. */
  readonly onNextPage: (() => void) | null;
  readonly onOpenPanel: (id: string) => void;
  readonly onShowPlan: () => void;
  /** Показать причину отказа у нажатой кнопки. */
  readonly onProblem: (button: HTMLElement) => void;
}

export interface ISheetDecision {
  readonly action: ISheetAction | null;
  /** «Что случилось» рядом с главной кнопкой; `null` - ошибки нет или это и есть главная. */
  readonly problem: ISheetAction | null;
  /** Вопрос перед повторным расчётом; `null` - спрашивать не о чем. */
  readonly confirm: ICadConvertConfirmProps | null;
  readonly hint: string | null;
  readonly pending: boolean;
  readonly waiting: boolean;
  readonly onAction: (kind: SheetActionKind, button: HTMLElement) => void;
  readonly next: ISheetNext | null;
  /** Лист принят, и роль может вернуть его на проверку. */
  readonly revocable: boolean;
  readonly notes: readonly ISheetNote[];
  readonly closes: readonly string[];
}

const NOT_SHOWN = 'Построенный чертёж не показан: принимать нечего.';

/** Решение по открытому листу: какая кнопка главная, что она делает и что о ней сказать. */
export const useSheetDecision = ({
  shown,
  group,
  approval,
  cad,
  pipelineSheet,
  section,
  canApprove,
  canCompute,
  volumeOnly,
  taken,
  checking,
  onNextPage,
  onOpenPanel,
  onShowPlan,
  onProblem,
}: IDecisionInput): ISheetDecision => {
  const { bar, side } = cad;
  const mask = side.monolith;
  const compute = useSheetCompute(side.convert, pipelineSheet);

  const byMask = approval?.byMask === true;
  const loading = !byMask && bar?.loading === true;
  const blocked = approval
    ? (approval.block ?? (loading || byMask || bar?.geometryShown ? null : NOT_SHOWN))
    : null;
  const check =
    byMask && mask && maskStepsLeft(mask)
      ? { blocked: maskCheckBlock(mask), running: checking && mask.review?.step != null }
      : null;
  const reviewed = group === 'reviewed' || approval?.reviewed === true;
  // Том КР считают целиком, одного листа в нём не пересчитать: кнопка ведёт к запуску тома.
  const volume = section === 'kr' && !!side.monolithVolume;
  const action = shown
    ? sheetActionOf({
        group: reviewed ? 'reviewed' : group,
        approval: approval && {
          blocked,
          hasNext: approval.nextLabel !== null,
          several: !byMask && (bar?.views.length ?? 0) > 1,
        },
        canApprove,
        check,
        canCompute: canCompute && !volumeOnly && !taken && (volume || side.convert !== null),
      })
    : null;
  const maskLoading = byMask && mask?.masksLoading === true;
  const deciding = action?.kind === 'accept' || action?.kind === 'check';
  const ready = action?.kind === 'accept' && action.blocked === null;

  const forward = approval?.nextLabel ?? null;
  const next: ISheetNext | null = !shown
    ? null
    : approval && forward !== null && (reviewed || approval.canSkip)
      ? { hint: `Дальше: ${forward}`, onClick: approval.onNext }
      : reviewed && onNextPage
        ? { hint: 'Непроверенных листов нет', onClick: onNextPage }
        : null;

  const notes: ISheetNote[] = [
    ...(shown && approval?.error ? [{ tone: 'alert' as const, text: approval.error }] : []),
    ...(shown && compute.note ? [compute.note] : []),
    ...(shown && canCompute && volumeOnly && group === 'rest'
      ? [{ tone: 'note' as const, text: VOLUME_ONLY_HINT }]
      : []),
    ...(shown && canApprove && !canCompute && !volumeOnly && group === 'rest'
      ? [{ tone: 'note' as const, text: 'Расчёт листа запускают на широком экране' }]
      : []),
    // Причина загрузки мелькнула бы строкой на каждом листе: кнопка в это время просто ждёт.
    ...(deciding && action.blocked !== null && !maskLoading
      ? [{ tone: 'note' as const, text: action.blocked }]
      : []),
    ...(ready && approval?.hint ? [{ tone: 'note' as const, text: approval.hint }] : []),
  ];

  const onAction = (kind: SheetActionKind, button: HTMLElement) => {
    if (kind === 'accept') approval?.onApprove();
    if (kind === 'compute') {
      if (volume) onOpenPanel('job');
      else compute.start();
    }
    if (kind === 'problem') {
      // У листа тома причина - в задании тома, а оно показано в панели.
      if (byMask || volumeOnly) onOpenPanel('job');
      else onProblem(button);
    }
    if (kind === 'check' && mask?.review) {
      onOpenPanel('review');
      if (bar?.floor3d?.mode === '3d') onShowPlan();
      const state = reviewState(mask.sheet, mask.review.snapshotId);
      // Лист с замечаниями открывается на них: шаги человек начнёт сам, когда сверит исправления.
      if (mask.review.step === null && state === 'open') mask.review.show(0);
    }
  };

  return {
    action,
    problem: shown ? sheetProblemOf(group, action) : null,
    confirm: compute.confirm,
    hint: forward === null ? null : `Дальше: ${forward}`,
    pending: approval?.pending === true || compute.pending,
    waiting: deciding && (loading || maskLoading),
    onAction,
    next,
    revocable: shown && reviewed && canApprove,
    notes,
    closes: ready ? (approval?.closes ?? []) : [],
  };
};
