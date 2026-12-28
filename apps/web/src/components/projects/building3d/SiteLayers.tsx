import type { FC, ReactNode } from 'react';

import { SegmentedControl } from '@/components/ui';
import type { SiteTone } from '@/lib/cad/building-viewer-colors';
import type { MaskLayer } from '@/lib/cad/slab-preview';

import { MaskLayerSelect } from './MaskLayerSelect';
import { ModelColors } from './ModelColors';
import { Check } from './shell/Check';
import { PanelGroup } from './shell/PanelGroup';

/** Галочка модели: есть не у всякой сборки, поэтому список собирает экран. */
export interface ISiteToggle {
  readonly key: string;
  readonly label: string;
  readonly checked: boolean;
  readonly disabled?: boolean;
  readonly onChange: (checked: boolean) => void;
}

interface ISiteLayersProps {
  /** Пробная и исходная версии модели; версия одна - `null`. */
  readonly trial: boolean | null;
  readonly onTrial: (trial: boolean) => void;
  readonly layer: MaskLayer;
  readonly onLayer: (layer: MaskLayer) => void;
  readonly shown: readonly ISiteToggle[];
  readonly view: readonly ISiteToggle[];
  readonly tones: readonly SiteTone[];
  readonly note: ReactNode;
}

const toggles = (items: readonly ISiteToggle[]) =>
  items.map(({ key, label, checked, disabled, onChange }) => (
    <Check key={key} checked={checked} disabled={disabled} onChange={onChange}>
      {label}
    </Check>
  ));

/** «Конструкции» сборки объекта: версия, слои, пометки высот и цвета. */
export const SiteLayers: FC<ISiteLayersProps> = ({
  trial,
  onTrial,
  layer,
  onLayer,
  shown,
  view,
  tones,
  note,
}) => (
  <div className="divide-y divide-border">
    {trial !== null && (
      <PanelGroup title="Версия модели">
        <SegmentedControl
          label="Версия модели"
          className="w-full bg-bg [&>button]:flex-1"
          options={[
            { value: 'trial', label: 'Пробная' },
            { value: 'source', label: 'Исходная' },
          ]}
          value={trial ? 'trial' : 'source'}
          onChange={(value) => onTrial(value === 'trial')}
        />
      </PanelGroup>
    )}
    <PanelGroup title="Показать">
      <MaskLayerSelect layer={layer} onChange={onLayer} />
      {toggles(shown)}
    </PanelGroup>
    {view.length > 0 && <PanelGroup title="Вид">{toggles(view)}</PanelGroup>}
    <div className="flex flex-col gap-[var(--s-4)] px-[var(--s-5)] py-[var(--s-4)] text-xs">
      <ModelColors tones={tones} labels={{ slab: 'Плиты К1' }} />
      <p className="text-muted">{note}</p>
    </div>
  </div>
);
