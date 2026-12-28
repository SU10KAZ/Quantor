'use client';

import { useCallback, type FC, type ReactNode } from 'react';

import { useBuildingSnapshot } from '@/lib/overview/snapshot-queries';

interface ISnapshotImageProps {
  readonly image: Blob;
  readonly className: string;
}

/** Адрес картинки живёт вместе с элементом: сменился снимок или ушёл с экрана - освобождается. */
const SnapshotImage: FC<ISnapshotImageProps> = ({ image, className }) => {
  const attach = useCallback(
    (node: HTMLImageElement | null) => {
      if (node === null) return undefined;
      const url = URL.createObjectURL(image);
      node.src = url;
      return () => URL.revokeObjectURL(url);
    },
    [image],
  );
  // Адрес появляется только в браузере, и оптимизировать `next/image` здесь нечего.
  return (
    <picture className="block size-full">
      <img ref={attach} alt="Модель здания" data-testid="building-snapshot" className={className} />
    </picture>
  );
};

interface IBuildingSnapshotProps {
  readonly projectId: string;
  /** Пока `false`, снимок не запрашивается: карточка ещё не на экране. */
  readonly enabled: boolean;
  /** Ещё не ясно, будет ли запрос. */
  readonly waiting?: boolean;
  readonly loading: ReactNode;
  /** Снимка нет или его ещё не спрашивали. */
  readonly empty: ReactNode;
  /** Снимок не пришёл: есть ли он, неизвестно. */
  readonly failed: (retry: () => void) => ReactNode;
  /** Обёртка картинки, например ссылка. */
  readonly frame?: (image: ReactNode) => ReactNode;
}

/** Снимок модели «Здания» целиком, на фоне того блока, где стоит. */
export const BuildingSnapshot: FC<IBuildingSnapshotProps> = ({
  projectId,
  enabled,
  waiting = false,
  loading,
  empty,
  failed,
  frame,
}) => {
  const snapshot = useBuildingSnapshot(projectId, enabled);

  if (waiting || (enabled && snapshot.isPending)) return loading;
  if (enabled && snapshot.isError && !snapshot.data) return failed(() => void snapshot.refetch());
  if (!snapshot.data) return empty;
  const image = <SnapshotImage image={snapshot.data} className="size-full object-contain" />;
  return frame ? frame(image) : image;
};
