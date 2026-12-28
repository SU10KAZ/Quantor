'use client';

import type { FC, ReactNode } from 'react';

import { Skeleton } from '@/components/ui';
import { IconBim } from '@/components/ui/icons';

import { BuildingSnapshot } from '../BuildingSnapshot';

interface IHouseThumbnailProps {
  readonly projectId: string;
  /** Точно известно, что листы есть: модель из них можно построить. */
  readonly hasSheets: boolean;
  /** Карточка на экране, и листы расчёта в проекте есть. */
  readonly enabled: boolean;
  /** Ещё не ясно, есть ли листы. */
  readonly waiting: boolean;
}

const NoPicture: FC<{ readonly children: ReactNode }> = ({ children }) => (
  <span className="flex flex-col items-center gap-[var(--s-3)] text-center text-sm text-muted">
    <IconBim aria-hidden="true" className="size-[48px] opacity-45" />
    {children}
  </span>
);

/** Миниатюра проекта: снимок его модели здания. Нет снимка - нейтральный значок. */
export const HouseThumbnail: FC<IHouseThumbnailProps> = ({
  projectId,
  hasSheets,
  enabled,
  waiting,
}) => (
  <span className="flex size-full items-center justify-center p-[var(--s-4)]">
    <BuildingSnapshot
      projectId={projectId}
      enabled={enabled}
      waiting={waiting}
      loading={<Skeleton className="h-[60%] w-[36%] rounded-[var(--radius-sm)]" />}
      empty={<NoPicture>{hasSheets && 'Модель ещё не построена'}</NoPicture>}
      failed={() => <NoPicture>Картинка не загрузилась</NoPicture>}
    />
  </span>
);
