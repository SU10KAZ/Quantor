'use client';

import type { FC, ReactNode } from 'react';

import { cx } from '@/components/ui';

interface ICanvasPanesProps {
  /** План: чертёж и всё, что лежит поверх него. */
  children: ReactNode;
  /** 3D этажа или листа; `null` - показан один план. */
  scene: ReactNode;
  /** План и 3D делят область пополам; иначе 3D закрывает план. */
  beside: boolean;
  guided?: boolean;
  guideView?: 'plan' | 'split' | '3d';
  /** Полоса инструментов и карточка: на плане, а когда 3D его закрывает - поверх 3D. */
  overlay?: ReactNode;
  /** Переключатель источника над 3D. */
  sceneTools?: ReactNode;
  /** Карточка под 3D в режиме «Рядом». */
  sceneFooter?: ReactNode;
}

/**
 * Холст рабочей области: план и 3D. План не размонтируется ни в одном режиме, меняется только его
 * место: растр листа и камера живут дальше. На узком экране половины встают друг под другом.
 */
export const CanvasPanes: FC<ICanvasPanesProps> = ({
  children,
  scene,
  beside,
  guided,
  guideView,
  overlay = null,
  sceneTools = null,
  sceneFooter = null,
}) => {
  const planOnly = guided && guideView === 'plan';
  const split = beside && scene !== null && (!guided || !guideView || guideView === 'split');
  const covered = scene !== null && !split && !planOnly;
  return (
    <div
      className={cx(
        'absolute inset-0',
        split &&
          (guided ? 'flex flex-col md:flex-row landscape:flex-row' : 'flex flex-col xl:flex-row'),
      )}
    >
      <div
        data-testid="plan-pane"
        inert={guided && covered}
        className={split ? 'relative min-h-0 min-w-0 flex-1' : 'absolute inset-0'}
      >
        {children}
        {!covered && overlay}
      </div>
      {scene !== null && (
        <div
          data-testid="scene-pane"
          inert={planOnly}
          className={cx(
            'flex min-h-0 min-w-0 flex-col',
            planOnly && 'invisible pointer-events-none',
            split
              ? 'relative flex-1 border-border-strong max-xl:border-t xl:border-l'
              : 'absolute inset-0',
          )}
        >
          {sceneTools && (
            <div className="flex-none border-b border-border bg-surface px-[var(--s-4)] py-[var(--s-2)] empty:hidden">
              {sceneTools}
            </div>
          )}
          <div className="relative min-h-0 flex-1">
            {scene}
            {covered && overlay}
          </div>
          {split && sceneFooter}
        </div>
      )}
    </div>
  );
};
