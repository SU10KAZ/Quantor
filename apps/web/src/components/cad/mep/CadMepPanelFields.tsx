'use client';

import type { FC } from 'react';

import { ClearableInput } from '@/components/ui/ClearableInput';

interface ICadMepPanelFieldsProps {
  panels: string;
  width: string;
  onPanels: (value: string) => void;
  onWidth: (value: string) => void;
  /** Ошибки показываются после первой попытки отправки. */
  panelsProblem: string | null;
  widthProblem: string | null;
  showProblems: boolean;
}

const LABEL = 'flex min-w-0 flex-col gap-[var(--s-2)] text-sm';

/** Щиты этажа для ЭОМ и СС: их число и ширина корпуса, мм. Из листа этажа не читаются. */
export const CadMepPanelFields: FC<ICadMepPanelFieldsProps> = ({
  panels,
  width,
  onPanels,
  onWidth,
  panelsProblem,
  widthProblem,
  showProblems,
}) => (
  <>
    <label className={LABEL}>
      <span>Щитов на этаже</span>
      <ClearableInput
        label="Щитов на этаже"
        inputMode="numeric"
        autoComplete="off"
        placeholder="пусто — минимум"
        value={panels}
        onChange={(event) => onPanels(event.target.value)}
        onClear={() => onPanels('')}
        aria-invalid={showProblems && panelsProblem !== null}
      />
      <span className="text-xs text-muted">
        По одному на квартирный стояк: этажи стояков подписаны на схемах ВРУ. Пусто — минимум, по 6
        квартир на щит, с замечанием.
      </span>
      {showProblems && panelsProblem && (
        <span role="alert" className="text-xs text-danger">
          {panelsProblem}
        </span>
      )}
    </label>
    <label className={LABEL}>
      <span>Ширина щита, мм</span>
      <ClearableInput
        label="Ширина щита, мм"
        inputMode="numeric"
        autoComplete="off"
        placeholder="пусто — по числу квартир"
        value={width}
        onChange={(event) => onWidth(event.target.value)}
        onClear={() => onWidth('')}
        aria-invalid={showProblems && widthProblem !== null}
      />
      {showProblems && widthProblem && (
        <span role="alert" className="text-xs text-danger">
          {widthProblem}
        </span>
      )}
    </label>
  </>
);
