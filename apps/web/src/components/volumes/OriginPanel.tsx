'use client';

import type { FC } from 'react';

import { Button, Dialog } from '@/components/ui';

import type { IOrigin } from './origin';
import { OriginDetails, originSubtitle, originTitle } from './OriginDetails';

interface IOriginPanelProps {
  readonly projectId: string;
  readonly origin: IOrigin;
  readonly onClose: () => void;
}

/** От 1280 px - колонка справа от таблицы, она не уезжает при прокрутке. */
export const OriginAside: FC<IOriginPanelProps> = ({ projectId, origin, onClose }) => (
  <aside
    aria-label={originTitle(origin)}
    className="scroll-area sticky top-[var(--h-topbar)] hidden h-[calc(100dvh-var(--h-topbar))] w-[360px] flex-none flex-col gap-[var(--s-6)] border-l border-border bg-bg p-[var(--s-7)] xl:flex 2xl:w-[440px]"
  >
    <header className="flex items-start justify-between gap-[var(--s-4)]">
      <div className="min-w-0">
        <h2 className="m-0 text-xl font-semibold">{originTitle(origin)}</h2>
        <p className="m-0 mt-[var(--s-2)] text-sm text-muted">{originSubtitle(origin)}</p>
      </div>
      <Button variant="ghost" iconOnly aria-label="Закрыть" onClick={onClose}>
        <span aria-hidden="true" className="text-lg leading-none">
          ×
        </span>
      </Button>
    </header>
    <OriginDetails projectId={projectId} origin={origin} />
  </aside>
);

/** Уже 1280 px - окно: на телефоне оно выезжает снизу. */
export const OriginDialog: FC<IOriginPanelProps & { readonly open: boolean }> = ({
  projectId,
  origin,
  open,
  onClose,
}) => (
  <Dialog
    open={open}
    onClose={onClose}
    title={originTitle(origin)}
    description={originSubtitle(origin)}
    footer={
      <Button className="ml-auto" onClick={onClose}>
        Закрыть
      </Button>
    }
  >
    <OriginDetails projectId={projectId} origin={origin} />
  </Dialog>
);
