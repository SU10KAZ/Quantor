'use client';

import type { FC } from 'react';

import { Button } from '@/components/ui';
import { useFloor3dDxf } from '@/lib/cad/floor3d-dxf';
import type { ICadViewParams } from '@/lib/cad/view-queries';

interface IFloorDxfDownloadProps {
  readonly params: ICadViewParams;
  readonly floorName: string;
}

/** 3D DXF выбранного этажа для AutoCAD: файл готовит задание, затем появляется ссылка. */
export const FloorDxfDownload: FC<IFloorDxfDownloadProps> = ({ params, floorName }) => {
  const dxf = useFloor3dDxf(params, `${params.jobId}:${params.pageIndex}:${params.view}`);
  const preparing = dxf.phase === 'preparing';
  return (
    <section
      aria-label="Выгрузка в DXF"
      className="flex flex-col gap-[var(--s-2)] p-[var(--s-5)] text-xs text-muted"
    >
      <h3 className="text-sm font-medium text-text">Этаж в DXF</h3>
      <p>{floorName}, трёхмерный файл для AutoCAD</p>
      <div>
        {dxf.phase === 'ready' && dxf.url !== null ? (
          <a
            href={dxf.url}
            download={dxf.fileName}
            className="press inline-flex min-h-[44px] items-center text-sm text-accent hover:underline"
          >
            Скачать DXF
          </a>
        ) : (
          <Button className="min-h-[44px]" disabled={preparing} onClick={dxf.start}>
            {preparing ? 'Готовим файл…' : dxf.phase === 'failed' ? 'Повторить' : 'Подготовить DXF'}
          </Button>
        )}
      </div>
      {dxf.error !== null && (
        <p role="alert" className="text-danger [overflow-wrap:anywhere]">
          {dxf.error}
        </p>
      )}
    </section>
  );
};
