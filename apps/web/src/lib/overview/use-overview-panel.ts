'use client';

import { usePathname, useRouter, useSearchParams } from 'next/navigation';

/** Открытая обработка живёт в адресе: `?doc=` - одного документа, `?panel=processing` - проекта. */
export type OverviewPanel =
  { readonly kind: 'document'; readonly id: string } | { readonly kind: 'project' };

export interface IOverviewPanelState {
  readonly panel: OverviewPanel | null;
  readonly show: (panel: OverviewPanel | null) => void;
}

export const useOverviewPanel = (): IOverviewPanelState => {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const id = params.get('doc');

  return {
    panel: id
      ? { kind: 'document', id }
      : params.get('panel') === 'processing'
        ? { kind: 'project' }
        : null,
    show: (panel) => {
      const next = new URLSearchParams(params.toString());
      next.delete('doc');
      next.delete('panel');
      if (panel?.kind === 'document') next.set('doc', panel.id);
      if (panel?.kind === 'project') next.set('panel', 'processing');
      const query = next.toString();
      router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    },
  };
};
