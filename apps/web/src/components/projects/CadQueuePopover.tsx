'use client';

import { useEffect, useId, useRef, useState, type FC } from 'react';

import { cx } from '@/components/ui';
import { IconQueue } from '@/components/ui/icons';
import { useCadQueue } from '@/lib/cad/queue-queries';

import { CadQueueCard } from './CadQueueCard';
import { CadScaleNeededCard, useCadScaleNeeded } from './CadScaleNeededCard';

/**
 * Компактный триггер очереди CAD в верхней панели рядом с переключателем темы.
 *
 * Когда в очереди или у исполнителя есть активные задания, иконка оживает (вращающаяся дуга
 * с импульсом при выполнении или плавное кольцо при ожидании) и показывает счётчик.
 * По нажатию открывается поповер со списком листов без масштаба и очередью CAD.
 */

export interface ICadQueuePopoverProps {
  readonly projectId: string;
}

const DynamicQueueIcon: FC<{ readonly state: 'running' | 'queued' | 'idle' }> = ({ state }) => {
  if (state === 'running') {
    return (
      <span className="relative grid size-[17px] flex-none place-items-center">
        <span
          aria-hidden="true"
          className="pointer-events-none absolute -inset-1 rounded-full bg-accent/25 motion-safe:animate-ping"
        />
        <svg
          aria-hidden="true"
          viewBox="0 0 24 24"
          width="17"
          height="17"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.1"
          strokeLinecap="round"
          className="relative motion-safe:animate-spin"
        >
          <circle cx="12" cy="12" r="8.5" className="opacity-25" />
          <path d="M12 3.5a8.5 8.5 0 0 1 8.5 8.5" />
          <path d="M12 20.5a8.5 8.5 0 0 1-8.5-8.5" className="opacity-65" />
        </svg>
      </span>
    );
  }

  if (state === 'queued') {
    return (
      <svg
        aria-hidden="true"
        viewBox="0 0 24 24"
        width="17"
        height="17"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.9"
        strokeLinecap="round"
        strokeDasharray="4 4"
        className="flex-none motion-safe:animate-[spin_3s_linear_infinite]"
      >
        <circle cx="12" cy="12" r="8.5" />
      </svg>
    );
  }

  return <IconQueue className="size-[17px] flex-none" />;
};

export const CadQueuePopover: FC<ICadQueuePopoverProps> = ({ projectId }) => {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelId = useId();

  const queue = useCadQueue(projectId, true);
  const scaleNeeded = useCadScaleNeeded(projectId, true);

  const items = queue.data?.items ?? [];
  const projectRunning = items.filter((item) => item.status === 'running').length;
  const projectQueued = items.filter((item) => item.status === 'queued').length;
  const globalRunning = queue.data?.running_total ?? 0;
  const globalQueued = queue.data?.queued_total ?? 0;

  const isRunning = projectRunning > 0 || globalRunning > 0;
  const isQueued = !isRunning && (projectQueued > 0 || globalQueued > 0);
  const state: 'running' | 'queued' | 'idle' = isRunning ? 'running' : isQueued ? 'queued' : 'idle';
  const activeCount =
    projectRunning + projectQueued > 0
      ? projectRunning + projectQueued
      : globalRunning + globalQueued;
  const scaleNeededCount = scaleNeeded.data?.total ?? 0;

  useEffect(() => {
    if (!open) return;

    const onPointerDown = (event: PointerEvent) => {
      if (!containerRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };

    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  const statusParts: string[] = [];
  if (isRunning) {
    statusParts.push(`выполняется ${Math.max(projectRunning, globalRunning)}`);
  }
  if (projectQueued > 0 || globalQueued > 0) {
    statusParts.push(`в очереди ${Math.max(projectQueued, globalQueued)}`);
  }
  if (scaleNeededCount > 0) {
    statusParts.push(`нужен масштаб: ${scaleNeededCount}`);
  }
  const ariaLabel =
    statusParts.length > 0 ? `Очередь CAD: ${statusParts.join(', ')}` : 'Очередь CAD';

  return (
    <div ref={containerRef} className="sm:relative">
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={panelId}
        aria-label={ariaLabel}
        title={ariaLabel}
        data-testid="cad-queue-trigger"
        data-state={state}
        className={cx(
          'press relative inline-flex h-[var(--h-ctl)] items-center gap-[var(--s-3)] rounded-[var(--radius-sm)] border px-[var(--s-4)]',
          'max-md:h-[44px] max-md:min-w-[44px] max-md:justify-center max-md:px-[var(--s-3)]',
          'transition-colors duration-[var(--dur-fast)]',
          isRunning
            ? 'border-accent/45 bg-accent-soft text-accent hover:border-accent/70'
            : isQueued
              ? 'border-border-strong bg-surface-muted text-text hover:border-border-control'
              : 'border-transparent text-muted hover:border-border-control hover:bg-surface-muted hover:text-text',
          open && 'border-border-control bg-surface-muted text-text',
        )}
      >
        <DynamicQueueIcon state={state} />
        <span className="hidden text-xs font-medium whitespace-nowrap sm:inline">Очередь CAD</span>
        {activeCount > 0 && (
          <span
            className={cx(
              'mono rounded-full px-[5px] py-[1px] text-micro leading-tight font-semibold',
              isRunning ? 'bg-accent text-accent-contrast' : 'bg-accent/20 text-accent',
            )}
          >
            {activeCount}
          </span>
        )}
        {scaleNeededCount > 0 && (
          <span
            aria-hidden="true"
            className="absolute -top-[2px] -right-[2px] size-[9px] rounded-full border-2 border-surface bg-warning"
          />
        )}
      </button>

      {open && (
        <div
          id={panelId}
          role="dialog"
          aria-label="Очередь CAD"
          className="animate-rise absolute top-[calc(100%+var(--s-2))] right-[var(--s-5)] z-40 flex max-h-[min(78dvh,640px)] w-[min(440px,calc(100%-var(--s-5)*2))] flex-col overflow-y-auto overscroll-contain rounded-[var(--radius-md)] border border-border-strong bg-surface shadow-[var(--shadow-2)] sm:right-0 sm:w-[440px]"
        >
          <CadScaleNeededCard projectId={projectId} embedded />
          <CadQueueCard projectId={projectId} embedded />
        </div>
      )}
    </div>
  );
};
