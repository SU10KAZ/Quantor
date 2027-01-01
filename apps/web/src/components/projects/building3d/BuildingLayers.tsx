import type { FC, ReactNode } from 'react';

import type { SiteTone } from '@/lib/cad/building-viewer-colors';
import {
  FACADE_KINDS,
  type ArKind,
  type BuildingKind,
  type FacadeKind,
} from '@/lib/cad/building-kinds';

import { BuildingCalcRows } from './BuildingCalcRows';
import { ModelColors } from './ModelColors';
import { Check } from './shell/Check';
import { PanelGroup } from './shell/PanelGroup';
import type { IBuildingCalc } from './useBuildingCalc';
import type { IBuildingFacades } from './useBuildingFacades';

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

/** «Окна фасада» - не «Окна» из группы «Показать»: те стоят в проёмах плана этажа. */
const FACADE_TITLES: Readonly<Record<FacadeKind, string>> = {
  facade_cladding: 'Облицовка фасада',
  facade_bands: 'Цоколь и пояски',
  facade_curtain_walls: 'Витражи',
  facade_windows: 'Окна фасада',
  facade_balconies: 'Балконы/лоджии',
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
  /** Панель «ВИС (ЭОМ СС)» вместо общего списка расчётов; стены включаются в ней. */
  readonly mepPanel?: ReactNode;
  readonly wallsHidden: boolean;
  readonly onWallsHidden: (hidden: boolean) => void;
  /** «Показать внутри»: оболочки изделий расчётов полупрозрачны. */
  readonly inside: boolean;
  readonly onInside: (inside: boolean) => void;
  readonly tones: readonly SiteTone[];
  /** Виды АР, которые есть у показанных этажей; нет ни одного - группы «Элементы АР» нет. */
  readonly arKinds?: readonly ArKind[];
  /** Слои фасада; нет или флаг выключен - группы «Фасадная оболочка» нет. */
  readonly facades?: Pick<IBuildingFacades, 'available' | 'on' | 'onOn' | 'note'>;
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
  mepPanel,
  wallsHidden,
  onWallsHidden,
  inside,
  onInside,
  tones,
  arKinds = NO_AR,
  facades,
}) => (
  <div className="divide-y divide-border">
    {mepPanel}
    <PanelGroup title="Показать">
      <KindChecks kinds={KINDS} off={off} onOff={onOff} />
    </PanelGroup>
    {/* Слой АР и фасад прячутся вместе со стенами: галочки без них ничего не показали бы. */}
    {!wallsHidden && arKinds.length > 0 && (
      <PanelGroup title="Элементы АР">
        <KindChecks
          kinds={arKinds.map((kind) => [kind, AR_TITLES[kind]] as const)}
          off={off}
          onOff={onOff}
        />
      </PanelGroup>
    )}
    {!wallsHidden && facades?.available && (
      <PanelGroup title="Фасадная оболочка">
        {FACADE_KINDS.map((kind) => (
          <Check
            key={kind}
            checked={facades.on.has(kind)}
            onChange={(checked) => {
              const next = new Set(facades.on);
              if (checked) next.add(kind);
              else next.delete(kind);
              facades.onOn(next);
            }}
          >
            {FACADE_TITLES[kind]}
          </Check>
        ))}
        <p className="flex flex-wrap items-center gap-x-[var(--s-4)] gap-y-[var(--s-1)] text-xs text-muted">
          <span className="inline-flex items-center gap-[var(--s-2)]">
            <span
              aria-hidden="true"
              className="size-3 rounded-sm border border-border-control bg-muted"
            />
            принято
          </span>
          <span className="inline-flex items-center gap-[var(--s-2)]">
            <span
              aria-hidden="true"
              className="size-3 rounded-sm border border-dashed border-border-control"
            />
            кандидат, бледнее
          </span>
        </p>
        {facades.note !== null && (
          <p role="status" className="text-xs text-muted">
            {facades.note}
          </p>
        )}
      </PanelGroup>
    )}
    <PanelGroup title="Вид">
      <Check checked={exploded} disabled={explodeDisabled} onChange={onExploded}>
        Разнести этажи
      </Check>
      {!mepPanel && (
        <Check checked={wallsHidden} onChange={onWallsHidden}>
          Скрыть стены
        </Check>
      )}
      {calc.available && (
        <Check checked={inside} onChange={onInside}>
          Показать внутри
        </Check>
      )}
    </PanelGroup>
    {!mepPanel && calc.available && (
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
