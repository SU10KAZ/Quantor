'use client';

import type { CadDecisionRead, CadRouteJobRead } from '@quantor/api-client';
import { useRef, useState, type FC } from 'react';

import { Button } from '@/components/ui';
import { approveBlock, mepErrorText } from '@/lib/cad/mep-gates';
import { useApproveCadView } from '@/lib/cad/mep-queries';
import type { ICadViewParams } from '@/lib/cad/view-queries';

import { CadMepDecision, CadMepRevoked } from './CadMepDecision';
import { CadMepRevoke } from './CadMepRevoke';

interface ICadMepApprovalProps {
  /** Вид родителя: задание, попытка с результатом, лист, вид. */
  parent: ICadViewParams;
  approval: CadDecisionRead | null;
  /** Открытые замечания вида; `null` - ещё не прочитаны. */
  openRemarks: number | null;
  /** Отозванные одобрения вида, старые сверху. */
  revoked?: readonly CadDecisionRead[];
  /** Route-задания вида: по ним видно, приняты ли трассы по этому одобрению. */
  routeJobs?: readonly CadRouteJobRead[];
  /** Роль может одобрять и отзывать; `false` - этих кнопок нет. */
  canEdit?: boolean;
}

/** Шаг 1: «Принять вид». Приёмка вида - решение человека, без него трассы не строятся. */
export const CadMepApproval: FC<ICadMepApprovalProps> = ({
  parent,
  approval,
  openRemarks,
  revoked = [],
  routeJobs = [],
  canEdit = true,
}) => {
  // Кнопка одобрения исчезает вместе с решением: фокус остаётся на этом же блоке.
  const root = useRef<HTMLDivElement>(null);
  const approve = useApproveCadView(parent);
  const [problem, setProblem] = useState<string | null>(null);

  if (approval) {
    const accepted = routeJobs.some((route) => route.accepted && route.approval_id === approval.id);
    return (
      <div ref={root} tabIndex={-1} className="flex min-w-0 flex-col gap-[var(--s-3)]">
        <CadMepDecision title="Вид принят" decision={approval}>
          {canEdit && (
            <CadMepRevoke
              params={parent}
              decision={approval}
              label="Отозвать приёмку вида"
              consequence="Трассы по этому виду больше нельзя будет строить и принимать, пока вид не принят заново. Запись о приёмке вида сохранится."
              blockedReason={
                accepted
                  ? 'По этой приёмке вида приняты трассы: сначала отзовите принятие трасс.'
                  : null
              }
            />
          )}
        </CadMepDecision>
        <CadMepRevoked decisions={revoked} />
      </div>
    );
  }

  const block = approveBlock(approval, openRemarks);

  return (
    <div ref={root} tabIndex={-1} className="flex min-w-0 flex-col items-start gap-[var(--s-3)]">
      <CadMepRevoked decisions={revoked} />
      {canEdit ? (
        <Button
          variant="primary"
          loading={approve.isPending}
          disabled={block !== null}
          onClick={() => {
            root.current?.focus();
            setProblem(null);
            approve.mutate({}, { onError: (error) => setProblem(mepErrorText(error)) });
          }}
          className="max-md:h-[44px] max-md:w-full"
        >
          Принять вид
        </Button>
      ) : (
        <p className="text-xs text-muted">Вид не принят.</p>
      )}
      {canEdit && block && (
        <p className="text-xs text-muted" role="note">
          {block}
        </p>
      )}
      {problem && (
        <p role="alert" className="text-xs text-danger [overflow-wrap:anywhere]">
          {problem}
        </p>
      )}
    </div>
  );
};
