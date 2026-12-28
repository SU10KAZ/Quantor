import type { FC } from 'react';

import { Button, SegmentedControl } from '@/components/ui';
import type { SiteTone } from '@/lib/cad/building-viewer-colors';
import type { MaskLayer } from '@/lib/cad/slab-preview';

import { MaskLayerSelect } from './MaskLayerSelect';
import { ModelColors } from './ModelColors';
import { Check } from './shell/Check';
import { PanelGroup } from './shell/PanelGroup';

export type SlabMode = 'all' | 'solo' | 'plan';

/** Лестница, которую можно показать отдельно. */
export interface ISlabStairs {
  readonly count: number;
  readonly floor: number;
  /** Показаны только лестницы: сколько линий восстановлено на плане. */
  readonly inferred: number | null;
}

interface ISlabLayersProps {
  readonly mode: SlabMode;
  /** WebGL недоступен: остаётся только план. */
  readonly flatOnly: boolean;
  readonly onMode: (mode: SlabMode) => void;
  readonly layer: MaskLayer;
  readonly onLayer: (layer: MaskLayer) => void;
  readonly exploded: boolean;
  readonly explodeDisabled: boolean;
  readonly onExploded: (exploded: boolean) => void;
  readonly stairs: ISlabStairs | null;
  readonly onStairs: () => void;
  readonly tones: readonly SiteTone[];
}

/** «Конструкции» модели по листам КР: вид корпуса, слои, лестницы и цвета. */
export const SlabLayers: FC<ISlabLayersProps> = ({
  mode,
  flatOnly,
  onMode,
  layer,
  onLayer,
  exploded,
  explodeDisabled,
  onExploded,
  stairs,
  onStairs,
  tones,
}) => (
  <div className="divide-y divide-border">
    <PanelGroup title="Показать">
      {stairs !== null && stairs.inferred !== null ? (
        <p>Только лестницы</p>
      ) : (
        <MaskLayerSelect layer={layer} onChange={onLayer} />
      )}
    </PanelGroup>
    {!flatOnly && (
      <PanelGroup title="Вид">
        <SegmentedControl
          label="Вид корпуса"
          className="w-full [&>button]:flex-1"
          value={mode}
          onChange={onMode}
          options={[
            { value: 'all', label: 'Корпус в 3D' },
            { value: 'solo', label: 'Один этаж' },
            { value: 'plan', label: 'План' },
          ]}
        />
        <Check checked={exploded} disabled={explodeDisabled} onChange={onExploded}>
          Разнести этажи
        </Check>
      </PanelGroup>
    )}
    {stairs !== null && (
      <PanelGroup title={`Лестницы между этажами, ${stairs.count}`}>
        <p className="pb-[var(--s-2)] text-xs text-muted">
          Пробная форма: подъёмы равные, жёлтым восстановлен разрыв на плане. Вырез в плите не
          подтверждён, в объём лестницы не входят.
          {stairs.inferred !== null &&
            ` Этажи ${stairs.floor} → ${stairs.floor + 1}, восстановлено линий: ${stairs.inferred}.`}
        </p>
        <Button onClick={onStairs}>
          {stairs.inferred !== null
            ? 'Показать этаж'
            : `Лестница ${stairs.floor} → ${stairs.floor + 1}`}
        </Button>
      </PanelGroup>
    )}
    <div className="px-[var(--s-5)] py-[var(--s-4)] text-xs">
      <ModelColors tones={tones} labels={{ step: 'Лестницы' }} />
    </div>
  </div>
);
