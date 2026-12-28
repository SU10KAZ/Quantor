import type { CadPipelineSheetRead } from '@quantor/api-client';
import type { FC } from 'react';

import type {
  IWorkspaceCadBarProps,
  IWorkspaceCadMonolith,
  IWorkspaceSheetApproval,
} from '@/components/workspace/cad/types';
import type { IWorkspaceCad } from '@/components/workspace/cad/useWorkspaceCad';
import type { SheetGroup } from '@/lib/sheet-status';

import { SheetDecision } from './SheetDecision';
import { SheetNotes } from './SheetNotes';
import { useSheetDecision } from './useSheetDecision';

interface IDecisionBarProps {
  readonly approval: IWorkspaceSheetApproval | null;
  readonly mask?: IWorkspaceCadMonolith | null;
  readonly bar?: Partial<IWorkspaceCadBarProps>;
  readonly group?: SheetGroup | null;
  readonly canApprove?: boolean;
  /** Открыта правка или обмер: решения в строке нет. */
  readonly shown?: boolean;
  readonly onNextPage?: (() => void) | null;
  readonly onOpenPanel?: (id: string) => void;
  readonly onProblem?: (button: HTMLElement) => void;
  readonly convert?: IWorkspaceCad['side']['convert'];
  readonly volumeOnly?: boolean;
  readonly taken?: boolean;
  readonly pipelineSheet?: CadPipelineSheetRead | null;
  /** Телефон: решение стоит в нижней полосе. */
  readonly phone?: boolean;
}

const nothing = () => undefined;

/** Для тестов: решение по листу и строка под ним - с тем же хуком, что у страницы. */
export const DecisionBar: FC<IDecisionBarProps> = ({
  approval,
  mask = null,
  bar = {},
  group = approval?.reviewed ? 'reviewed' : 'review',
  canApprove = true,
  shown = true,
  onNextPage = null,
  onOpenPanel = nothing,
  onProblem = nothing,
  convert = null,
  volumeOnly = false,
  taken = false,
  pipelineSheet = null,
  phone = false,
}) => {
  const decision = useSheetDecision({
    shown,
    group,
    approval,
    cad: {
      bar: { views: [1], loading: false, geometryShown: true, ...bar },
      side: { monolith: mask, monolithVolume: null, convert },
    } as unknown as IWorkspaceCad,
    pipelineSheet,
    section: mask ? 'kr' : 'ar',
    canApprove,
    canCompute: true,
    volumeOnly,
    taken,
    checking: true,
    onNextPage,
    onOpenPanel,
    onShowPlan: nothing,
    onProblem,
  });
  return (
    <>
      <SheetDecision {...decision} wide={phone} />
      <SheetNotes
        notes={decision.notes}
        approval={shown ? approval : null}
        closes={decision.closes}
      />
    </>
  );
};
