'use client';

import { useEffect, useRef, useState, type FC, type ReactNode } from 'react';

import { Button } from '@/components/ui';

/**
 * «Здание» в панели узкого экрана: своя сцена three.js создаётся только по нажатию. Дальше его
 * сворачивает кнопка самой колонки. Высота колонки подогнана под панель: её холст и список забирают
 * касание себе. В «Рядом» панель ниже 180 px, и низ колонки прокручивается за её шапку.
 */
export const CadFloor3dBuildingSlot: FC<{ readonly children: ReactNode }> = ({ children }) => {
  const [opened, setOpened] = useState(false);
  const slot = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = slot.current;
    if (opened && element?.parentElement) element.parentElement.scrollTop = element.offsetTop;
  }, [opened]);

  if (!opened) {
    return (
      <Button className="h-[44px] flex-none self-start" onClick={() => setOpened(true)}>
        Здание
      </Button>
    );
  }
  return (
    <div
      ref={slot}
      className="flex-none [&>aside:has([aria-expanded=true])]:h-[max(calc((100cqh-53px)/2-1px),180px)]"
    >
      {children}
    </div>
  );
};
