'use client';

import type { FC } from 'react';

import { SegmentedControl } from '@/components/ui';
import type { CanvasMode, IWorkspaceCadBarProps } from '@/components/workspace/cad/types';

const MODES: readonly { value: CanvasMode; label: string; hint: string }[] = [
  { value: 'plan', label: 'План', hint: 'Только чертёж листа' },
  { value: 'split', label: 'Рядом', hint: 'План и 3D на одном экране, выбор общий' },
  { value: '3d', label: '3D', hint: 'Только 3D этажа' },
];

const SOURCES = [
  { value: 'masks', label: 'Контуры', hint: 'Контуры листа, поднятые на условную высоту' },
  { value: 'dxf', label: 'Этаж с высотами', hint: 'Этаж с высотами по разрезам и трассами' },
] as const;

type Floor3d = NonNullable<IWorkspaceCadBarProps['floor3d']>;

/** План, рядом или 3D. */
export const SheetViewSwitch: FC<{ readonly floor3d: Floor3d }> = ({ floor3d }) => (
  <SegmentedControl
    label="Режим холста"
    value={floor3d.mode}
    options={MODES}
    onChange={floor3d.onModeChange}
    className="rounded-[var(--radius-md)] bg-surface-muted max-lg:[&_button]:min-w-[44px]"
  />
);

/** Что поднято в 3D, когда у листа есть и контуры КР, и этаж по DXF; иначе ничего. */
export const SheetSourceSwitch: FC<{ readonly floor3d: Floor3d | null }> = ({ floor3d }) =>
  floor3d && floor3d.mode !== 'plan' && floor3d.source && floor3d.onSourceChange ? (
    <SegmentedControl
      compact
      label="Источник 3D"
      value={floor3d.source}
      options={SOURCES}
      onChange={floor3d.onSourceChange}
      className="rounded-[var(--radius-sm)] bg-surface shadow-[var(--shadow-1)] max-lg:h-[44px]"
    />
  ) : null;
