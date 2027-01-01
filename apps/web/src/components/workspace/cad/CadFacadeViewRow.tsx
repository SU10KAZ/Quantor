'use client';

import type { FacadeBindingRead, FacadeViewRead } from '@quantor/api-client';
import type { FC } from 'react';

import { Button, StatusBadge, cx } from '@/components/ui';
import { IconReset } from '@/components/ui/icons';
import {
  FACADE_ACCEPT_BLOCKED,
  canAcceptFacade,
  facadeAxesText,
  facadeBodyText,
  facadePlaceText,
  facadeScaleText,
  facadeStatusLabel,
  mmOrEmpty,
} from '@/lib/cad/facades';
import { bindingDeviationMm, bindingIssueCodes, facadeElementCounts } from '@/lib/cad/facades-v2';
import { FACADE_BINDING_BADGES, facadeIssueText } from '@/lib/cad/facades-v2-queries';

import { CadFacadeViewTabs, FacadeFloorsList, FacadeWindowsTable } from './CadFacadeViewTabs';
import type { IFacadeViewExtras } from './facades-v2-types';
import type { IWorkspaceCadFacades } from './types';

interface ICadFacadeViewRowProps {
  view: FacadeViewRead;
  busy: boolean;
  active: boolean;
  onSelect: IWorkspaceCadFacades['onSelectView'];
  onOpenPage: IWorkspaceCadFacades['onOpenPage'];
  onDecide: IWorkspaceCadFacades['onDecide'];
  /** Привязка к зданию и площади (ADR-0082); нет ни их, ни элементов оболочки - строка прежняя. */
  extras?: IFacadeViewExtras;
  /** `false` - только просмотр: кнопок решения у вида нет, статус остаётся бейджем. */
  canEdit?: boolean;
}

const TONES = { accepted: 'success', candidate: 'warning', rejected: 'neutral' } as const;

/** Привязка вида к 3D: статус, наибольшее отклонение осей, покрытые грани и замечания. */
const FacadeBindingLine: FC<{ binding: FacadeBindingRead }> = ({ binding }) => {
  const badge = FACADE_BINDING_BADGES[binding.binding_status];
  const deviation = bindingDeviationMm(binding);
  const edges = binding.covered_edge_ids ?? null;
  const parts = [
    deviation === null ? null : `отклонение осей до ${mmOrEmpty(deviation)} мм`,
    edges === null ? null : `граней: ${edges.length}`,
  ].filter((part): part is string => part !== null);
  const issues = bindingIssueCodes(binding);
  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-1)]" data-testid="facade-binding">
      <span className="flex flex-wrap items-center gap-[var(--s-2)] text-micro text-muted">
        3D: <StatusBadge tone={badge.tone}>{badge.label}</StatusBadge>
        {parts.length > 0 && <span>{parts.join(' · ')}</span>}
      </span>
      {issues.length > 0 && (
        <span className="text-micro text-warning [overflow-wrap:anywhere]">
          {issues.map(facadeIssueText).join('; ')}
        </span>
      )}
    </div>
  );
};

/**
 * Вид фасада: заголовок, оси, тип, привязка по отметкам, число окон и решения человека. Раскрытие -
 * окна (высоты от ±0,000, положение от оси `axis_from`) и отметки с этажами. Щелчок по заголовку
 * открывает страницу вида в рабочей области. Строка после решения остаётся на месте: меняются бейдж
 * и кнопки; кандидат отмечен полосой слева, у принятого и отклонённого одна кнопка «Вернуть».
 * У вида с оболочкой фасада вместо раскрытия - привязка к 3D, счётчики классов и вкладки состава.
 */
export const CadFacadeViewRow: FC<ICadFacadeViewRowProps> = ({
  view,
  busy,
  active,
  onSelect,
  onOpenPage,
  onDecide,
  extras,
  canEdit = true,
}) => {
  const binding = extras?.bindings.get(view.id) ?? null;
  const takeoff = extras?.takeoffs.get(view.id) ?? null;
  const elements = view.elements_v2 ?? [];
  const counts = facadeElementCounts(elements);
  const shell = elements.length > 0 || binding !== null || takeoff !== null;
  const acceptable = canAcceptFacade(view);
  const place = facadePlaceText(view);
  const title = view.title.trim() !== '' ? view.title : `Фасад, стр. ${view.page_index + 1}`;
  return (
    <li
      className={cx(
        'flex min-w-0 flex-col gap-[var(--s-2)] rounded-[var(--radius-sm)] border px-[var(--s-2)] py-[var(--s-2)]',
        active ? 'border-accent bg-accent-soft' : 'border-border',
        view.status === 'candidate' && 'border-l-[3px] border-l-warning',
      )}
      data-testid="facade-view"
      data-status={view.status}
    >
      <div className="flex min-w-0 flex-wrap items-start gap-[var(--s-2)]">
        <button
          type="button"
          title="Открыть страницу вида"
          aria-pressed={active}
          onClick={() => {
            onSelect(view.id);
            onOpenPage(view.page_index);
          }}
          className={cx(
            'flex min-h-[32px] min-w-[9rem] flex-1 flex-col items-start justify-center text-left max-md:min-h-[44px]',
            view.status === 'rejected' && 'opacity-60',
          )}
        >
          <span className="flex w-full min-w-0 items-center gap-x-[var(--s-2)]">
            <span className="truncate text-xs font-medium">{title}</span>
            <span className="ml-auto shrink-0">
              <StatusBadge tone={TONES[view.status]}>{facadeStatusLabel(view.status)}</StatusBadge>
            </span>
          </span>
          <span className="text-micro text-muted [overflow-wrap:anywhere]">
            {[facadeAxesText(view), place, facadeBodyText(view.body), facadeScaleText(view)]
              .filter((part): part is string => part !== null)
              .join(' · ')}
          </span>
          <span className="text-micro text-muted">
            окон: {view.window_count} · этажей: {view.floors.length} · марок осей:{' '}
            {view.axes.length}
          </span>
        </button>
        {canEdit && (
          <div className="ml-auto flex shrink-0 gap-[var(--s-1)]">
            {view.status === 'candidate' ? (
              <>
                <Button
                  compact
                  variant="primary"
                  className="max-md:h-[44px]"
                  aria-label={`Принять: ${title}`}
                  title={acceptable ? 'Принять' : FACADE_ACCEPT_BLOCKED}
                  disabled={busy || !acceptable}
                  onClick={() => onDecide([view.id], 'accept')}
                >
                  <span aria-hidden="true">✓</span> Принять
                </Button>
                <Button
                  compact
                  iconOnly
                  aria-label={`Отклонить: ${title}`}
                  title="Отклонить"
                  disabled={busy}
                  onClick={() => onDecide([view.id], 'reject')}
                >
                  <span aria-hidden="true">✕</span>
                </Button>
              </>
            ) : (
              <Button
                compact
                variant="ghost"
                className="max-md:h-[44px]"
                icon={<IconReset />}
                aria-label={`Вернуть в кандидаты: ${title}`}
                title="Вернуть в кандидаты"
                disabled={busy}
                onClick={() => onDecide([view.id], 'reset')}
              >
                Вернуть
              </Button>
            )}
          </div>
        )}
      </div>

      {binding !== null && <FacadeBindingLine binding={binding} />}
      {counts.length > 0 && (
        <p className="text-micro text-muted" data-testid="facade-counts">
          {counts.map(({ label, count }) => `${label}: ${count}`).join(' · ')}
        </p>
      )}
      {shell && (
        <CadFacadeViewTabs
          view={view}
          takeoff={takeoff}
          activeElement={extras?.activeElement ?? null}
          onSelectElement={
            extras?.onSelectElement
              ? (element) => {
                  // Элемент выделяется на своём листе.
                  if (element !== null) {
                    onSelect(view.id);
                    onOpenPage(view.page_index);
                  }
                  extras.onSelectElement?.(element);
                }
              : undefined
          }
        />
      )}
      {!shell && (view.windows.length > 0 || view.floors.length > 0 || view.marks.length > 0) && (
        <details className="flex min-w-0 flex-col gap-[var(--s-2)]">
          <summary className="min-h-[32px] cursor-pointer content-center text-xs text-muted max-md:min-h-[44px]">
            Окна и отметки
          </summary>
          {view.windows.length > 0 && <FacadeWindowsTable view={view} />}
          {view.floors.length > 0 && <FacadeFloorsList floors={view.floors} />}
        </details>
      )}
    </li>
  );
};
