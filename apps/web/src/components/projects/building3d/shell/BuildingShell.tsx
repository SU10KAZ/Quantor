'use client';

import { useEffect, useRef, useState, type FC, type KeyboardEvent, type ReactNode } from 'react';

import { HeaderMenu, MENU_ITEM } from '@/components/shell/HeaderMenu';
import { Button, cx, StatusBadge } from '@/components/ui';
import { IconChevronRight, IconMore } from '@/components/ui/icons';
import { Splitter } from '@/components/workspace/Splitter';

import { useResizableWidth } from '../useResizableWidth';
import { useBuildingChrome } from './building-chrome';
import { ModelBar, type BarPanel } from './ModelBar';

/** Карточка: ширину меняют разделителем, хранится в `localStorage`. */
const CARD_WIDTH = { min: 280, max: 640, initial: 344 } as const;
const CARD_WIDTH_KEY = 'quantor.building3d.sideWidth';

type Panel = BarPanel | 'setup';

const TITLES: Readonly<Record<Exclude<Panel, 'layers'>, string>> = {
  download: 'Скачать модель',
  setup: 'Настроить модель',
};

export interface IBuildingShellProps {
  /** Доступное имя экрана. */
  readonly label: string;
  readonly rail: ReactNode;
  /** Что показано: «Всё здание» или имя этажа. На телефоне это кнопка списка этажей. */
  readonly current: string;
  readonly stage: ReactNode;
  readonly card: ReactNode;
  /** Среди показанных листов есть не принятые человеком. */
  readonly unverified: boolean;
  /** Пометки в углу модели; функция открывает «Настроить модель». */
  readonly notes?: (openSetup: () => void) => ReactNode;
  /** Вместо панели под моделью: у подробного вида этажа своя. */
  readonly strip?: ReactNode;
  readonly whole: boolean;
  readonly onWhole: () => void;
  readonly measuring?: boolean;
  readonly onMeasure?: () => void;
  readonly layers?: ReactNode;
  readonly download?: ReactNode;
  readonly setup?: ReactNode;
  /** В «Настроить модель» есть несохранённый ввод: Esc панель не закрывает. */
  readonly setupDirty?: boolean;
  /** Как назвать панель слоёв: на «ВИС» в ней сети. */
  readonly layersLabel?: string;
}

/**
 * Каркас «Здания»: этажи слева, модель, карточка справа. На планшете карточка под моделью, на телефоне
 * список этажей открывается поверх модели. Всё, что меняет вид модели, - в панели под ней и в «Ещё».
 */
export const BuildingShell: FC<IBuildingShellProps> = ({
  label,
  rail,
  current,
  stage,
  card,
  unverified,
  notes,
  strip,
  whole,
  onWhole,
  measuring = false,
  onMeasure,
  layers,
  download,
  setup,
  setupDirty = false,
  layersLabel = 'Конструкции',
}) => {
  const { menu } = useBuildingChrome();
  const [panel, setPanel] = useState<Panel | null>(null);
  const [railOpen, setRailOpen] = useState(false);
  const [cardWidth, setCardWidth] = useResizableWidth(CARD_WIDTH_KEY, CARD_WIDTH);
  const container = useRef<HTMLElement>(null);

  const contents: Readonly<Record<Panel, ReactNode>> = { layers, download, setup };
  const shown = strip === undefined && panel !== null && contents[panel] ? panel : null;
  const toggle = (next: Panel) => {
    setRailOpen(false);
    setPanel(shown === next ? null : next);
  };
  // Esc закрывает панель и до снятия выбора этажа не доходит.
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key !== 'Escape' || (shown === null && !railOpen)) return;
    event.preventDefault();
    if (shown === 'setup' && setupDirty) return;
    setPanel(null);
    setRailOpen(false);
  };
  const close = useRef<HTMLButtonElement>(null);
  // Пункт меню, открывший панель, исчез вместе с меню: без этого Esc до панели не дойдёт.
  useEffect(() => {
    if (shown === 'setup') close.current?.focus({ preventScroll: true });
  }, [shown]);
  // Кнопка подробного вида на телефоне ниже модели: открытый вид остался бы за краем экрана.
  const detailed = strip !== undefined;
  useEffect(() => {
    if (detailed && container.current) container.current.scrollTop = 0;
  }, [detailed]);
  const cardStyle: Record<string, string> = { '--building-card': `${cardWidth}px` };

  return (
    <section
      ref={container}
      aria-label={label}
      onKeyDown={onKeyDown}
      // Ширина карточки меняется пользователем - динамическое значение.
      style={cardStyle}
      className="touch-scope flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto bg-bg [overscroll-behavior:contain] lg:flex-row lg:overflow-hidden"
    >
      <div className="relative z-10 flex h-[62dvh] min-h-[360px] min-w-0 flex-none lg:h-auto lg:min-h-0 lg:flex-1">
        <aside
          aria-label="Этажи"
          onClick={(event) => {
            if (event.target instanceof Element && event.target.closest('[data-rail-row]'))
              setRailOpen(false);
          }}
          className={`${railOpen ? 'absolute inset-0 z-30 flex pt-[60px]' : 'hidden'} min-h-0 flex-none flex-col bg-surface md:static md:flex md:w-[188px] md:border-r md:border-border md:pt-0 lg:w-[212px]`}
        >
          {rail}
        </aside>
        <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
          {strip}
          {/* Панель под моделью здание не закрывает: холст заканчивается над ней. */}
          <div className={cx('relative min-h-0 flex-1', strip === undefined && 'mb-[64px]')}>
            {stage}
          </div>
          <div className="pointer-events-none absolute inset-x-0 top-0 z-30 flex items-start gap-[var(--s-3)] p-[var(--s-3)]">
            <Button
              className="pointer-events-auto max-w-[50%] flex-none shadow-[var(--shadow-1)] md:hidden"
              aria-expanded={railOpen}
              aria-label={railOpen ? 'Закрыть список этажей' : `Этажи: ${current}`}
              onClick={() => {
                setPanel(null);
                setRailOpen(!railOpen);
              }}
            >
              <span className="truncate">{railOpen ? 'Закрыть' : current}</span>
              {!railOpen && <IconChevronRight className="size-4 rotate-90" />}
            </Button>
            {strip === undefined && !railOpen && (
              <>
                {/* На телефоне открытая панель доходит до верха модели: пометки легли бы на неё. */}
                <div
                  className={cx(
                    'flex min-w-0 flex-1 flex-wrap items-center gap-[var(--s-2)]',
                    shown !== null && 'max-md:invisible',
                  )}
                >
                  {unverified && (
                    <span className="pointer-events-auto">
                      <StatusBadge tone="warning" wrap>
                        Не проверено человеком
                      </StatusBadge>
                    </span>
                  )}
                  {notes?.(() => setPanel('setup'))}
                </div>
                {(menu || setup) && (
                  <div className="pointer-events-auto">
                    <HeaderMenu
                      label="Ещё по зданию"
                      trigger={<IconMore />}
                      triggerClassName="border border-border bg-surface shadow-[var(--shadow-1)]"
                    >
                      {setup && (
                        <button
                          type="button"
                          role="menuitem"
                          tabIndex={-1}
                          className={MENU_ITEM}
                          onClick={() => setPanel('setup')}
                        >
                          {TITLES.setup}
                        </button>
                      )}
                      {menu}
                    </HeaderMenu>
                  </div>
                )}
              </>
            )}
          </div>
          {shown !== null && (
            <section
              aria-label={shown === 'layers' ? layersLabel : TITLES[shown]}
              className="absolute right-[var(--s-4)] bottom-[calc(var(--s-4)+60px)] left-[var(--s-4)] z-20 flex max-h-[calc(100%-136px)] flex-col overflow-hidden rounded-[var(--radius-lg)] border border-border-strong bg-surface-raised text-sm shadow-[var(--shadow-2)] md:left-1/2 md:w-[380px] md:max-w-[calc(100%-32px)] md:-translate-x-1/2"
            >
              <header className="flex flex-none items-center justify-between border-b border-border pl-[var(--s-5)]">
                <h2 className="text-md font-semibold">
                  {shown === 'layers' ? layersLabel : TITLES[shown]}
                </h2>
                <button
                  ref={close}
                  type="button"
                  aria-label="Закрыть панель"
                  className="press grid size-[44px] place-items-center text-lg text-muted hover:text-text"
                  onClick={() => setPanel(null)}
                >
                  ×
                </button>
              </header>
              <div className="scroll-area min-h-0 flex-1 overflow-y-auto [overscroll-behavior:contain]">
                {contents[shown]}
              </div>
            </section>
          )}
          {measuring && strip === undefined && (
            <p
              role="status"
              className="pointer-events-none absolute bottom-[calc(var(--s-4)+60px)] left-1/2 z-10 w-max max-w-[calc(100%-24px)] -translate-x-1/2 rounded-[var(--radius-sm)] border border-border bg-surface px-[var(--s-3)] py-[var(--s-2)] text-xs text-muted"
            >
              Отметьте на модели две точки
            </p>
          )}
          {strip === undefined && (
            <ModelBar
              whole={whole}
              onWhole={onWhole}
              measuring={measuring}
              onMeasure={onMeasure}
              panels={{ layers: Boolean(layers), download: Boolean(download) }}
              layersLabel={layersLabel}
              open={shown}
              onPanel={toggle}
            />
          )}
        </div>
      </div>
      <div className="hidden lg:flex">
        <Splitter
          side="right"
          label="Ширина карточки этажа"
          width={cardWidth}
          min={CARD_WIDTH.min}
          max={CARD_WIDTH.max}
          previewTarget={container}
          previewVariable="--building-card"
          onResize={setCardWidth}
        />
      </div>
      {/* Отступ снизу на телефоне - под ярлычок версии портала над нижней навигацией. */}
      <aside
        aria-label="Карточка"
        className="flex min-w-0 flex-none flex-col divide-y divide-border border-t border-border bg-surface text-sm max-md:pb-7 lg:min-h-0 lg:w-[var(--building-card)] lg:overflow-y-auto lg:border-t-0 lg:[overscroll-behavior:contain]"
      >
        {card}
      </aside>
    </section>
  );
};
