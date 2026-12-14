'use client';

import dynamic from 'next/dynamic';

export const MaskSheet3dLazy = dynamic(
  () => import('./MaskSheet3d').then((module) => module.MaskSheet3d),
  {
    ssr: false,
    loading: () => (
      <div role="status" className="absolute inset-0 z-20 grid place-items-center bg-bg text-sm">
        Загружаем 3D листа…
      </div>
    ),
  },
);
