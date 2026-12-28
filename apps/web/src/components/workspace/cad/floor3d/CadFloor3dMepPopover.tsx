'use client';

import type { FC } from 'react';

import type { IMepInfo } from '@/lib/cad/floor3d-mep-info';

import { CadFloor3dPopoverFrame } from './CadFloor3dPopoverFrame';
import { MepInfoBody } from './MepInfoBody';

interface ICadFloor3dMepPopoverProps {
  readonly info: IMepInfo;
  readonly anchor: { readonly x: number; readonly y: number };
  readonly bounds: { readonly width: number; readonly height: number };
  readonly onClose: () => void;
}

/** Карточка выбранной трассы или элемента ВИС: только просмотр. */
export const CadFloor3dMepPopover: FC<ICadFloor3dMepPopoverProps> = ({
  info,
  anchor,
  bounds,
  onClose,
}) => (
  <CadFloor3dPopoverFrame title={info.title} anchor={anchor} bounds={bounds} onClose={onClose}>
    <MepInfoBody key={info.title} info={info} />
  </CadFloor3dPopoverFrame>
);
