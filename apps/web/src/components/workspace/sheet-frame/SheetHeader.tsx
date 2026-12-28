'use client';

import { useState, type ComponentProps, type FC } from 'react';

import { TopBar } from '@/components/shell/TopBar';
import { Button } from '@/components/ui';
import { SheetTabs } from '@/components/workspace/SheetTabs';
import { useWorkspaceStore } from '@/store/workspace';

import { SheetMenu } from './SheetMenu';
import { SheetNotes } from './SheetNotes';
import { SheetPhoneHeader } from './SheetPhone';
import { SheetProcessing, type ISheetProcessingProps } from './SheetProcessing';
import { SheetRow } from './SheetRow';

/** Окно обработки: где стоит и что показывает; кнопку, у которой оно открыто, помнит страница. */
export type SheetProcessingContent = Omit<ISheetProcessingProps, 'anchor' | 'onClose'>;

interface ISheetHeaderProps {
  readonly project: { readonly id: string; readonly name: string | undefined };
  readonly sheetsHref: string;
  readonly phone: boolean;
  readonly compact: boolean;
  readonly tabs: ComponentProps<typeof SheetTabs>;
  readonly row: Omit<ComponentProps<typeof SheetRow>, 'menu' | 'list'>;
  readonly notes: ComponentProps<typeof SheetNotes>;
  readonly menu: (openProcessing: () => void) => ComponentProps<typeof SheetMenu>;
  /** `null` - расчёт листов закрыт. */
  readonly processing: SheetProcessingContent | null;
  /** Кнопка «Что случилось», у которой открыто окно; `null` - его открыли из меню или закрыли. */
  readonly problemAnchor: HTMLElement | null;
  readonly onProblemClose: () => void;
}

/** Верх экрана листа: шапка портала, вкладки листов, строка листа и пояснения к ней. */
export const SheetHeader: FC<ISheetHeaderProps> = ({
  project,
  sheetsHref,
  phone,
  compact,
  tabs,
  row,
  notes,
  menu,
  processing,
  problemAnchor,
  onProblemClose,
}) => {
  const [menuHost, setMenuHost] = useState<HTMLDivElement | null>(null);
  const [menuAnchor, setMenuAnchor] = useState<HTMLElement | null>(null);
  const listOpen = useWorkspaceStore((state) => state.compactPane === 'left');
  const setCompactPane = useWorkspaceStore((state) => state.setCompactPane);

  const anchor = problemAnchor ?? menuAnchor;
  const close = () => {
    setMenuAnchor(null);
    onProblemClose();
  };
  const sheetMenu = (
    <div ref={setMenuHost}>
      <SheetMenu
        {...menu(() => {
          onProblemClose();
          setMenuAnchor(menuHost?.querySelector('button') ?? null);
        })}
        views={phone ? row.views : null}
      />
    </div>
  );
  return (
    <>
      {phone ? (
        <div className="border-b border-border bg-surface">
          <SheetPhoneHeader
            projectId={project.id}
            // Переключатель вида - в меню, поэтому открытый вид назван в строке листа.
            heading={
              row.views
                ? { ...row.heading, place: `Вид ${row.views.value}, ${row.heading.place}` }
                : row.heading
            }
            menu={sheetMenu}
          />
        </div>
      ) : (
        <>
          {/* Вырез сверху уже учтён каркасом: второй раз не нужно. */}
          <div className="max-lg:[--safe-t:0px]">
            <TopBar project={project} section="sheets" sheetsHref={sheetsHref} ownHeading />
          </div>
          {/* Одна вкладка повторяла бы строку листа: ряд нужен, когда открыто несколько. */}
          {!compact && tabs.tabs.length > 1 && (
            <div className="flex h-[var(--h-ws-tabs)] min-w-0 border-b border-border bg-surface">
              <SheetTabs {...tabs} />
            </div>
          )}
          <SheetRow
            {...row}
            menu={sheetMenu}
            list={
              compact ? (
                <Button
                  data-pane="left"
                  aria-pressed={listOpen}
                  className="max-lg:h-[44px]"
                  onClick={() => setCompactPane(listOpen ? null : 'left')}
                >
                  Листы
                </Button>
              ) : null
            }
          />
        </>
      )}
      <SheetNotes {...notes} />
      {processing && anchor && <SheetProcessing {...processing} anchor={anchor} onClose={close} />}
    </>
  );
};
