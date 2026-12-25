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
}

/**
 * Холст рабочей области: план и 3D. План не размонтируется ни в одном режиме, меняется только его
 * место: растр листа и камера живут дальше. На узком экране половины встают друг под другом.
 */
export const CanvasPanes: FC<ICanvasPanesProps> = ({ children, scene, beside }) => {
  const split = beside && scene !== null;
  return (
    <div className={cx('absolute inset-0', split && 'flex flex-col xl:flex-row')}>
      <div
        data-testid="plan-pane"
        className={split ? 'relative min-h-0 min-w-0 flex-1' : 'absolute inset-0'}
      >
        {children}
      </div>
      {scene !== null && (
        <div
          data-testid="scene-pane"
          className={
            split
              ? 'relative min-h-0 min-w-0 flex-1 border-border-strong max-xl:border-t xl:border-l'
              : 'absolute inset-0'
          }
        >
          {scene}
        </div>
      )}
    </div>
  );
};
