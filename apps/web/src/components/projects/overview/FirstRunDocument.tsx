import type { CadFirstRunDocumentRead } from '@quantor/api-client';
import type { FC, ReactNode } from 'react';

import { SheetStatusMark } from '@/components/cad/SheetStatusMark';
import { Button, ButtonLink, cx } from '@/components/ui';
import { IconChevronRight, IconPdf } from '@/components/ui/icons';
import { documentAction, documentPlans, markStateOf } from '@/lib/overview/first-run';
import { sheetStatusOf } from '@/lib/sheet-status';

import { scaleSheetHref } from '../CadScaleNeededCard';

interface IFirstRunDocumentProps {
  readonly projectId: string;
  readonly document: CadFirstRunDocumentRead;
  /** Нет права запускать расчёт - нет и кнопок запуска; масштаб и причина ошибки видны. */
  readonly canUpload: boolean;
  readonly open: boolean;
  readonly onToggle: () => void;
  /** Обработка документа под строкой. */
  readonly children?: ReactNode;
}

// Столбцы одной ширины у всех строк: имя, планы, кнопка, состояние.
const ROW =
  'flex flex-wrap items-center gap-x-[var(--s-5)] px-[var(--s-5)] max-md:pb-[var(--s-5)] md:grid md:min-h-[64px] md:grid-cols-[minmax(0,1fr)_88px_148px_176px] md:px-[var(--s-6)] lg:grid-cols-[minmax(0,1fr)_112px_168px_208px]';

/** Документ на экране первого запуска: сколько планов, что с ними и что нужно от человека. */
export const FirstRunDocument: FC<IFirstRunDocumentProps> = ({
  projectId,
  document,
  canUpload,
  open,
  onToggle,
  children,
}) => {
  const action = documentAction(document);
  const plans = documentPlans(document);
  const failed = document.state === 'failed' || document.state === 'file_failed';
  const showAction = action !== null && !open && (action.kind === 'scale' || canUpload || failed);

  return (
    <li className="border-b border-border last:border-b-0">
      {/* На телефоне: имя, под ним состояние с числом планов и кнопка в одну линию. */}
      <div className={ROW}>
        <button
          type="button"
          aria-expanded={open}
          title={document.name}
          onClick={onToggle}
          className={cx(
            'flex min-h-[48px] min-w-0 basis-full cursor-pointer items-center gap-[var(--s-4)] text-left text-md hover:text-accent md:order-1 md:min-h-[64px]',
            open && 'text-accent',
          )}
        >
          <IconPdf width={16} height={16} className="flex-none text-muted" />
          <span className="line-clamp-2 min-w-0 flex-1 [overflow-wrap:anywhere]">
            {document.name}
          </span>
          <IconChevronRight
            width={14}
            height={14}
            className={cx('flex-none text-muted md:hidden', open && 'rotate-90')}
          />
        </button>
        <div className="flex min-w-0 flex-1 flex-wrap items-baseline md:contents">
          <span className="flex min-w-0 items-baseline gap-[var(--s-4)] text-md md:order-4 md:gap-[var(--s-3)]">
            <span className="flex w-[16px] flex-none justify-center md:w-[10px]">
              <SheetStatusMark status={sheetStatusOf(markStateOf(document))} />
            </span>
            {document.state_label}
          </span>
          {/* Прочерк нужен столбцу; под словом состояния на телефоне он ничего не добавляет. */}
          <span
            className={cx(
              'tabular text-md text-muted max-md:pl-[calc(16px+var(--s-4))] md:order-2',
              plans === '—' && 'max-md:hidden',
            )}
          >
            {plans}
          </span>
        </div>
        <span className="flex flex-none empty:max-md:hidden md:order-3 md:justify-end md:pr-[var(--s-4)]">
          {showAction &&
            (action.kind === 'scale' && document.scale_sheet ? (
              <ButtonLink
                href={scaleSheetHref(projectId, document.scale_sheet)}
                aria-label={`${action.label}: ${document.name}`}
                className="min-h-[44px]"
              >
                {action.label}
              </ButtonLink>
            ) : (
              <Button
                onClick={onToggle}
                aria-label={`${action.label}: ${document.name}`}
                className="min-h-[44px]"
              >
                {action.label}
              </Button>
            ))}
        </span>
      </div>
      {open && <div className="px-[var(--s-5)] pb-[var(--s-5)] md:px-[var(--s-6)]">{children}</div>}
    </li>
  );
};
