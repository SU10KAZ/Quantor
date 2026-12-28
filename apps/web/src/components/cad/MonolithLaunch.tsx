'use client';

import { useState, type FC } from 'react';

import { Button, cx, Dialog, DialogActions, StatusBadge, type BadgeTone } from '@/components/ui';
import {
  engineVersionLabel,
  shortEngineVersion,
  versionHint,
  type IEngineVersionInput,
} from '@/lib/cad/engine-version';
import type { MonolithLaunchStatus } from '@/lib/cad/monolith-launch';
import { useMonolithLaunch } from '@/lib/cad/useMonolithLaunch';

export interface IMonolithLaunchProps {
  readonly projectId: string;
  readonly revisionId: string;
  readonly title?: string;
  /** Способ не главный на странице: кнопка обычная и названа по источнику. */
  readonly secondary?: boolean;
  /** Версия контуров открытого листа; нет — версия всего тома. `null` — ещё не загружена. */
  readonly sheetVersion?: Pick<IEngineVersionInput, 'built' | 'builtAt'> | null;
  readonly className?: string;
  /** Нет - только пометка пересчёта и ход обработки, без запуска. */
  readonly canEdit?: boolean;
}

const TONES: Readonly<Record<MonolithLaunchStatus, BadgeTone>> = {
  none: 'neutral',
  queued: 'neutral',
  running: 'accent',
  done: 'success',
  failed: 'danger',
};

/** Построение контуров КР всего тома: кнопка, пометка «Доступен пересчёт» и ход обработки. */
export const MonolithLaunch: FC<IMonolithLaunchProps> = ({
  projectId,
  revisionId,
  title,
  secondary = false,
  sheetVersion,
  className,
  canEdit = true,
}) => {
  const { launch, report, loading, failed, refetch, start, pending, error } = useMonolithLaunch(
    projectId,
    revisionId,
  );
  const [confirming, setConfirming] = useState(false);
  const box = cx('flex min-w-0 flex-col gap-[var(--s-2)] text-xs', className);

  if (!launch || !report) {
    return (
      <div className={box} role="status">
        <span className="text-muted">
          {loading || !failed ? 'Загружаем состояние контуров…' : 'Состояние контуров не загружено'}
        </span>
        {failed && (
          <Button compact className="self-start" onClick={refetch}>
            Повторить
          </Button>
        )}
      </div>
    );
  }

  const current = report.current_generator_version;
  const version =
    sheetVersion === undefined
      ? { built: report.generator_version, builtAt: report.masks_built_at }
      : sheetVersion;
  const built = launch.rebuild && version ? engineVersionLabel({ ...version, current }) : null;
  const label = secondary
    ? `Построить по схемам КР${launch.rebuild ? ' заново' : ''}`
    : launch.label;
  const run = () => {
    setConfirming(false);
    start();
  };

  // Без права запуска и без новостей о расчёте говорить нечего.
  if (!canEdit && built?.state !== 'stale' && !launch.statusText) return null;

  return (
    <div className={box}>
      <div className="flex min-w-0 flex-wrap items-center gap-[var(--s-2)]">
        {title && <span className="font-medium text-text">{title}</span>}
        {/* Действующий расчёт - норма: пометка только у того, который можно пересчитать. */}
        {built?.state === 'stale' && (
          <span title={built.hint} className="inline-flex min-w-0">
            <StatusBadge tone="warning" dot={false} wrap>
              {built.text}
            </StatusBadge>
          </span>
        )}
        {canEdit && (
          <Button
            compact
            variant={launch.rebuild || secondary ? 'default' : 'primary'}
            className="max-md:h-[44px]"
            disabled={launch.blocked !== null || pending}
            title={built?.hint ?? versionHint(current && shortEngineVersion(current))}
            onClick={launch.rebuild ? () => setConfirming(true) : run}
          >
            {pending ? 'Запускаем…' : label}
          </Button>
        )}
      </div>
      {canEdit && launch.blocked && (
        <p className="m-0 text-muted [overflow-wrap:anywhere]">{launch.blocked}</p>
      )}
      {launch.statusText && (
        <div role="status" className="min-w-0">
          <StatusBadge tone={TONES[launch.status]} wrap>
            <span className="[overflow-wrap:anywhere]">{launch.statusText}</span>
          </StatusBadge>
        </div>
      )}
      {error && (
        <p role="alert" className="m-0 text-danger [overflow-wrap:anywhere]">
          Не удалось запустить: {error}
        </p>
      )}
      <Dialog
        open={confirming}
        onClose={() => setConfirming(false)}
        title="Построить контуры заново?"
        description="Весь том"
        footer={
          <DialogActions>
            <Button onClick={() => setConfirming(false)}>Отмена</Button>
            <Button variant="primary" disabled={launch.blocked !== null} onClick={run}>
              Построить заново
            </Button>
          </DialogActions>
        }
      >
        <ul className="m-0 flex list-disc flex-col gap-[var(--s-3)] pl-[var(--s-5)] text-sm">
          {launch.warnings.map((text) => (
            <li key={text}>{text}</li>
          ))}
        </ul>
      </Dialog>
    </div>
  );
};
