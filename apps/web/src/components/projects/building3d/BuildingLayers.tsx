import type { FC } from 'react';

import type { SiteTone } from '@/lib/cad/building-viewer-colors';
import type { ArKind, BuildingKind } from '@/lib/cad/building-kinds';

import { BuildingCalcRows } from './BuildingCalcRows';
import { ModelColors } from './ModelColors';
import { Check } from './shell/Check';
import { PanelGroup } from './shell/PanelGroup';
import type { IBuildingCalc } from './useBuildingCalc';

const KINDS: readonly (readonly [BuildingKind, string])[] = [
  ['monolith', 'Стены и колонны'],
  ['masonry', 'Кладка и перегородки'],
  ['windows', 'Окна'],
];

const AR_TITLES: Readonly<Record<ArKind, string>> = {
  doors: 'Двери',
  lift_doors: 'Двери лифтов',
  lintels: 'Перемычки',
  stairs: 'Лестницы',
  shafts: 'Шахты лифтов',
};

const NO_AR: readonly ArKind[] = [];

interface IBuildingLayersProps {
  readonly off: ReadonlySet<BuildingKind>;
  readonly onOff: (next: ReadonlySet<BuildingKind>) => void;
  readonly exploded: boolean;
  /** Замер идёт по собранному зданию: разнесённые этажи дали бы неверное расстояние. */
  readonly explodeDisabled: boolean;
  readonly onExploded: (exploded: boolean) => void;
  readonly calc: Pick<IBuildingCalc, 'available' | 'rows' | 'onToggle'>;
  readonly tones: readonly SiteTone[];
  /** Виды АР, которые есть у показанных этажей; нет ни одного - группы «Элементы АР» нет. */
  readonly arKinds?: readonly ArKind[];
}

interface IKindChecksProps extends Pick<IBuildingLayersProps, 'off' | 'onOff'> {
  readonly kinds: readonly (readonly [BuildingKind, string])[];
}

const KindChecks: FC<IKindChecksProps> = ({ kinds, off, onOff }) =>
  kinds.map(([kind, title]) => (
    <Check
      key={kind}
      checked={!off.has(kind)}
      onChange={(checked) => {
        const next = new Set(off);
        if (checked) next.delete(kind);
        else next.add(kind);
        onOff(next);
      }}
    >
      {title}
    </Check>
  ));

/** «Конструкции»: что видно на модели по листам, разнесение этажей, расчёты TENDER и цвета. */
export const BuildingLayers: FC<IBuildingLayersProps> = ({
  off,
  onOff,
  exploded,
  explodeDisabled,
  onExploded,
  calc,
  tones,
  arKinds = NO_AR,
}) => (
  <div className="divide-y divide-border">
    <PanelGroup title="Показать">
      <KindChecks kinds={KINDS} off={off} onOff={onOff} />
    </PanelGroup>
    {arKinds.length > 0 && (
      <PanelGroup title="Элементы АР">
        <KindChecks
          kinds={arKinds.map((kind) => [kind, AR_TITLES[kind]] as const)}
          off={off}
          onOff={onOff}
        />
      </PanelGroup>
    )}
    <PanelGroup title="Вид">
      <Check checked={exploded} disabled={explodeDisabled} onChange={onExploded}>
        Разнести этажи
      </Check>
    </PanelGroup>
    {calc.available && (
      <PanelGroup title="Расчёты TENDER">
        <BuildingCalcRows rows={calc.rows} onToggle={calc.onToggle} />
      </PanelGroup>
    )}
    {tones.length > 0 && (
      <div className="px-[var(--s-5)] py-[var(--s-4)] text-xs">
        <ModelColors tones={tones} />
      </div>
    )}
  </div>
);
