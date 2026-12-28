import type { FC, ReactNode } from 'react';

import { IconChevronRight } from '@/components/ui/icons';

interface IDisclosureProps {
  readonly title: string;
  readonly children: ReactNode;
}

/** Тихая раскрывающаяся строка карточки: подробности - по нажатию. */
export const Disclosure: FC<IDisclosureProps> = ({ title, children }) => (
  <details className="group/line min-w-0">
    <summary className="flex min-h-[44px] cursor-pointer list-none items-center gap-[var(--s-2)] text-sm text-muted hover:text-text lg:min-h-[34px] [&::-webkit-details-marker]:hidden">
      <IconChevronRight className="-ml-[3px] size-4 flex-none transition-transform group-open/line:rotate-90 motion-reduce:transition-none" />
      {title}
    </summary>
    <div className="min-w-0 pt-[var(--s-1)] pb-[var(--s-3)]">{children}</div>
  </details>
);
