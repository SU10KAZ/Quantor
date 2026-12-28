import type { MaskLayer } from '@/lib/cad/slab-preview';

import { modelSelect } from './model-select';

export const MaskLayerSelect = ({
  layer,
  onChange,
}: {
  layer: MaskLayer;
  onChange: (value: MaskLayer) => void;
}) => (
  <select
    aria-label="Конструкции по контурам"
    className={`${modelSelect} w-full`}
    value={layer}
    onChange={(e) => {
      const value = e.target.value;
      if (value === 'both' || value === 'verticals' || value === 'slabs') onChange(value);
    }}
  >
    <option value="both">Плиты, стены и колонны</option>
    <option value="verticals">Только стены и колонны</option>
    <option value="slabs">Только плиты</option>
  </select>
);
