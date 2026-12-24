'use client';

import type { FC } from 'react';

import { CadViewTitle } from '@/components/cad/viewer/CadViewTitle';
import { SegmentedControl } from '@/components/ui';
import { ToolButton } from '@/components/workspace/Toolbar';

import { EditModeToggle } from './EditModeToggle';
import { SheetApproval } from './SheetApproval';
import type { CanvasMode, IWorkspaceCadBarProps } from './types';

const MODES: readonly { value: CanvasMode; label: string; hint: string }[] = [
  { value: 'plan', label: 'План', hint: 'Только чертёж листа' },
  { value: 'split', label: 'Рядом', hint: 'План и 3D на одном экране, выбор общий' },
  { value: '3d', label: '3D', hint: 'Только 3D этажа' },
];

/**
 * Строка над холстом рабочей области на вкладке CAD: заголовок вида, переключатель видов и
 * «Вписать». DXF всегда показан наложением на PDF. Холст один - рабочей области, своего у строки нет.
 */
export const WorkspaceCadBar: FC<IWorkspaceCadBarProps> = ({
  diagnostics,
  views,
  view,
  onViewChange,
  onFit,
  notices,
  loading,
  approved = false,
  approval = null,
  editMode = null,
  geometryShown = false,
  floor3d = null,
}) => {
  return (
    <div
      data-testid="workspace-cad-bar"
      className="relative flex flex-none flex-col gap-[var(--s-2)] border-b border-border bg-surface px-[var(--s-5)] py-[var(--s-3)]"
    >
      <div className="flex min-w-0 flex-wrap items-center gap-x-[var(--s-5)] gap-y-[var(--s-3)]">
        <div className="flex min-w-0 flex-wrap items-center gap-x-[var(--s-4)] gap-y-[var(--s-2)]">
          {diagnostics ? (
            <CadViewTitle diagnostics={diagnostics} approved={approved} />
          ) : (
            <strong className="text-sm">Маски КР</strong>
          )}
          {diagnostics && views.length > 1 && view !== null && (
            <SegmentedControl
              label="Вид листа"
              value={view}
              options={views.map((item) => ({ value: item, label: `Вид ${item}` }))}
              onChange={onViewChange}
            />
          )}
        </div>
        {floor3d && (
          <SegmentedControl
            label="Режим холста"
            value={floor3d.mode}
            options={MODES}
            onChange={floor3d.onModeChange}
          />
        )}
        {floor3d && floor3d.mode !== 'plan' && floor3d.source && floor3d.onSourceChange && (
          <SegmentedControl
            label="Источник 3D"
            value={floor3d.source}
            options={[
              { value: 'masks', label: 'Маски КР' },
              { value: 'dxf', label: 'DXF' },
            ]}
            onChange={floor3d.onSourceChange}
          />
        )}
        {floor3d?.mode !== '3d' && (
          <ToolButton wide label="Вписать" hint="весь лист в экран" onClick={onFit}>
            Вписать
          </ToolButton>
        )}
        {editMode && <EditModeToggle {...editMode} />}
        {/* В «Правке» лист не одобряют: решение - после «Готово». */}
        {approval && !editMode?.editing && (
          <SheetApproval {...approval} loading={loading} geometryShown={geometryShown} />
        )}
      </div>
      {(notices.length > 0 || loading) && (
        <div className="flex max-h-[96px] flex-col gap-[var(--s-2)] overflow-auto overscroll-contain">
          {notices.map((notice) => (
            <p
              key={notice.text}
              role={notice.tone === 'alert' ? 'alert' : 'note'}
              className={
                notice.tone === 'alert'
                  ? 'text-xs text-danger [overflow-wrap:anywhere]'
                  : 'text-xs text-muted [overflow-wrap:anywhere]'
              }
            >
              {notice.text}
            </p>
          ))}
          {loading && (
            <p role="status" className="text-xs text-muted">
              Загрузка геометрии CAD…
            </p>
          )}
        </div>
      )}
    </div>
  );
};
