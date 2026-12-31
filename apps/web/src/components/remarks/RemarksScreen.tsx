'use client';

import type { CadRemarkListItem } from '@quantor/api-client';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useEffect, useMemo, useRef, useState, type FC } from 'react';

import { HeaderMenu, MENU_ITEM } from '@/components/shell/HeaderMenu';
import { TopBar } from '@/components/shell/TopBar';
import { EmptyState, ErrorState, SkeletonRows, cx } from '@/components/ui';
import { ClearableInput } from '@/components/ui/ClearableInput';
import { IconChevronRight, IconMore } from '@/components/ui/icons';
import { isIfcEnabled } from '@/lib/project-sections';
import { IfcRemarks } from './IfcRemarks';
import { cadAccess } from '@/lib/cad/access';
import { isClashesEnabled } from '@/lib/cad/clashes-queries';
import { cadErrorText } from '@/lib/cad/errors';
import {
  matchesRemarkFilter,
  matchesRemarkSearch,
  parseRemarkFilter,
  remarkRef,
  type RemarkFilter,
} from '@/lib/cad/remark-list';
import { useCadProjectRemarks, useExportCadRemarks } from '@/lib/cad/remark-thread-queries';
import { placeOf, sheetPlaces } from '@/lib/cad/sheet-places';
import { consistencyAccess } from '@/lib/consistency/access';
import { extractCode } from '@/lib/errors';
import { useProjectFloors } from '@/lib/overview/queries';
import { useFeatures, useMeta, useProject } from '@/lib/queries';
import { useSession } from '@/lib/session';
import { useCompact } from '@/lib/use-compact';

import { ClashReportsPanel } from './ClashReportsPanel';
import { NewRemarkButton } from './NewRemarkButton';
import { RemarkCard } from './RemarkCard';
import { RemarkFilters } from './RemarkFilters';
import { RemarkList } from './RemarkList';
import { RemarkQuestions } from './RemarkQuestions';
import { RemarkTabs } from './RemarkTabs';

/**
 * Замечания проекта (ADR-0066). Фильтр и выбранное замечание - в адресе, поэтому «назад» работает.
 * От lg выбрано первое замечание фильтра; от xl - три колонки: список, место на листе, панель.
 * Ниже lg карточка занимает место списка, на телефоне - весь экран; назад - кнопкой «К списку».
 * Рядом вкладка вопросов к документации - за своим флагом.
 */

interface IScreenProps {
  readonly projectId: string;
}

const MAIN = 'flex min-w-0 flex-1 flex-col lg:min-h-0 lg:overflow-hidden';
const PAD = 'px-[var(--s-5)] py-[var(--s-5)] md:px-[var(--s-6)]';

export const RemarksScreen: FC<IScreenProps> = ({ projectId }) => {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const meta = useMeta();
  const features = useFeatures();
  const access = cadAccess(meta.isSuccess, features);
  const canAsk = consistencyAccess(meta.isSuccess, features) === 'open';
  const ifc = isIfcEnabled(features);
  const frames = ifc && params.get('tab') === 'ifc';
  const questions = canAsk && params.get('tab') === 'questions';
  const canClash = isClashesEnabled(features);
  const clashes = canClash && params.get('tab') === 'clashes';
  const threads = !questions && !frames && !clashes;
  const project = useProject(projectId);
  const remarks = useCadProjectRemarks(projectId, access === 'open' && threads);
  const userId = useSession().data?.user?.id ?? null;
  const exporting = useExportCadRemarks(projectId);
  const [search, setSearch] = useState('');
  // Неотправленные ответы по `remarkRef`: карточка пересоздаётся при выборе другого замечания.
  const [drafts, setDrafts] = useState<ReadonlyMap<string, string>>(new Map());
  const compact = useCompact();
  const floors = useProjectFloors(projectId, access === 'open');
  const places = useMemo(() => sheetPlaces(floors.data), [floors.data]);
  // Этаж листа известен не всегда, лист - всегда.
  const placeText = (item: CadRemarkListItem): string =>
    placeOf(places, item)?.floors ?? `${item.document}, ${item.sheet_label}`;

  const items = remarks.data?.items ?? [];
  const counts = remarks.data?.counts ?? null;
  const filter = parseRemarkFilter(params.get('filter')) ?? 'open';
  const selected = params.get('remark');
  // Выбранное ищется во всём списке: после действия оно уходит из фильтра, а карточка остаётся.
  const card = items.find((item) => remarkRef(item) === selected) ?? null;
  const visible = items.filter(
    (item) => matchesRemarkFilter(item, filter, userId) && matchesRemarkSearch(item, search),
  );

  const hrefOf = (nextFilter: RemarkFilter, nextRemark: string | null) => {
    const next = new URLSearchParams(params.toString());
    next.set('filter', nextFilter);
    if (nextRemark === null) next.delete('remark');
    else next.set('remark', nextRemark);
    return `${pathname}?${next.toString()}`;
  };
  const go = (nextFilter: RemarkFilter, nextRemark: string | null) =>
    router.push(hrefOf(nextFilter, nextRemark), { scroll: false });

  // На широком экране карточка не пустует. Выбор пишется в адрес, чтобы после действия она не
  // перескочила на соседнее; на узком экране это увело бы со списка, поэтому там выбирает человек.
  const preselect =
    threads && !compact && selected === null && visible[0] ? remarkRef(visible[0]) : null;
  const preselectHref = preselect === null ? null : hrefOf(filter, preselect);
  useEffect(() => {
    if (preselectHref !== null) router.replace(preselectHref, { scroll: false });
  }, [preselectHref, router]);

  // Карточка на телефоне закрывает весь экран: фокус уходит в неё вместе с вниманием.
  const back = useRef<HTMLButtonElement>(null);
  const cardRef = card === null ? null : remarkRef(card);
  useEffect(() => {
    if (compact && cardRef !== null) back.current?.focus({ preventScroll: true });
  }, [compact, cardRef]);

  const shown = { id: projectId, name: project.data?.name };
  const bar = <TopBar project={shown} section="remarks" />;

  if (access === 'pending') {
    return (
      <>
        {bar}
        <main className={cx(MAIN, PAD)}>
          <SkeletonRows rows={6} />
        </main>
      </>
    );
  }

  if (access === 'hidden') {
    return (
      <>
        <TopBar project={shown} ownHeading />
        <main className={cx(MAIN, PAD)}>
          <EmptyState title="Страница не найдена" />
        </main>
      </>
    );
  }

  const numbers: Readonly<Record<RemarkFilter, number | null>> = {
    open: counts ? counts.open + counts.fixed : null,
    mine: counts?.mine_open ?? null,
    check: counts?.fixed ?? null,
    closed: counts?.closed ?? null,
  };

  const cardOpen = card !== null && threads;

  return (
    <>
      {bar}
      <main className={MAIN}>
        <div
          className={cx(
            'flex flex-none flex-wrap items-center gap-[var(--s-3)] border-b border-border bg-surface px-[var(--s-5)] py-[var(--s-3)]',
            cardOpen && 'max-lg:hidden',
          )}
        >
          {(ifc || canAsk || canClash) && (
            <RemarkTabs
              projectId={projectId}
              ifc={ifc}
              canAsk={canAsk}
              clashes={canClash}
              current={frames ? 'ifc' : clashes ? 'clashes' : questions ? 'questions' : 'list'}
            />
          )}
          {threads && (
            <div className="ml-auto flex flex-wrap items-center gap-[var(--s-3)]">
              {items.length > 0 && (
                <HeaderMenu label="Ещё по замечаниям" trigger={<IconMore />}>
                  <button
                    type="button"
                    role="menuitem"
                    tabIndex={-1}
                    disabled={exporting.isPending}
                    className={MENU_ITEM}
                    onClick={() => exporting.mutate()}
                  >
                    Выгрузить в Excel
                  </button>
                </HeaderMenu>
              )}
              {/* Главная кнопка на экране одна: у открытой карточки это её действие. */}
              <NewRemarkButton projectId={projectId} primary={!cardOpen} />
            </div>
          )}
        </div>
        {frames && <IfcRemarks projectId={projectId} />}
        {clashes && <ClashReportsPanel projectId={projectId} />}
        {questions && <RemarkQuestions projectId={projectId} />}
        {threads && exporting.isError && (
          <p role="alert" className="px-[var(--s-5)] py-[var(--s-3)] text-xs text-danger">
            Не удалось выгрузить в Excel. {cadErrorText(exporting.error)}
          </p>
        )}

        {threads && remarks.isPending && (
          <div className={PAD}>
            <SkeletonRows rows={6} />
          </div>
        )}
        {threads && remarks.isError && (
          <div className={PAD}>
            <ErrorState
              title="Замечания не загрузились"
              code={extractCode(remarks.error)}
              description={cadErrorText(remarks.error)}
              onRetry={() => void remarks.refetch()}
            />
          </div>
        )}
        {threads && remarks.data && items.length === 0 && (
          <div className={PAD}>
            <EmptyState
              title={ifc ? 'В обсуждениях пока нет замечаний' : 'Замечаний пока нет'}
              description="Замечание ставится на листе: откройте лист и отметьте участок во вкладке «Замечания»."
            />
          </div>
        )}
        {threads && items.length > 0 && (
          <div className="grid min-w-0 grid-cols-1 lg:min-h-0 lg:flex-1 lg:grid-cols-[minmax(280px,360px)_minmax(0,1fr)] lg:grid-rows-[minmax(0,1fr)]">
            <section
              aria-label="Список"
              className={cx(
                'touch-scope flex min-w-0 flex-col bg-surface lg:min-h-0 lg:border-r lg:border-border',
                card !== null && 'max-lg:hidden',
              )}
            >
              <div className="flex flex-none flex-col gap-[var(--s-3)] border-b border-border p-[var(--s-4)]">
                <RemarkFilters
                  value={filter}
                  numbers={numbers}
                  onChange={(value) => go(value, null)}
                />
                <ClearableInput
                  label="Поиск замечаний"
                  placeholder="Текст, лист, исполнитель"
                  type="search"
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                  onClear={() => setSearch('')}
                  wrapperClassName="w-full"
                />
              </div>
              <div className="min-w-0 lg:min-h-0 lg:flex-1 lg:overflow-y-auto lg:overscroll-contain">
                {visible.length > 0 ? (
                  <RemarkList
                    items={visible}
                    selected={selected}
                    placeOf={placeText}
                    onSelect={(item) => go(filter, remarkRef(item))}
                  />
                ) : (
                  <p className={cx('text-sm text-muted', PAD)}>По этому фильтру замечаний нет</p>
                )}
              </div>
            </section>
            <div
              className={cx(
                'flex min-w-0 flex-col lg:min-h-0 lg:overflow-y-auto lg:overscroll-contain',
                card === null
                  ? 'bg-canvas-well max-lg:hidden'
                  : 'max-md:fixed max-md:inset-0 max-md:z-50 max-md:overflow-y-auto max-md:overscroll-contain max-md:bg-surface max-md:pb-[var(--safe-b)]',
              )}
            >
              {card ? (
                <>
                  <div className="sticky top-0 z-10 flex flex-none items-center gap-[var(--s-3)] border-b border-border bg-surface px-[var(--s-3)] max-md:pt-[var(--safe-t)] lg:hidden">
                    <button
                      ref={back}
                      type="button"
                      aria-label="К списку"
                      title="К списку"
                      onClick={() => go(filter, null)}
                      className="press grid size-[44px] flex-none touch-manipulation place-items-center text-muted hover:text-text"
                    >
                      <IconChevronRight className="size-5 rotate-180" />
                    </button>
                    <h2 className="min-w-0 truncate text-md font-semibold">Замечание</h2>
                  </div>
                  <RemarkCard
                    key={remarkRef(card)}
                    projectId={projectId}
                    item={card}
                    place={placeText(card)}
                    draft={drafts.get(remarkRef(card)) ?? ''}
                    onDraftChange={(text) =>
                      setDrafts((current) => new Map(current).set(remarkRef(card), text))
                    }
                  />
                </>
              ) : (
                <p className={cx('text-sm text-text', PAD)}>Выберите замечание в списке</p>
              )}
            </div>
          </div>
        )}
      </main>
    </>
  );
};
