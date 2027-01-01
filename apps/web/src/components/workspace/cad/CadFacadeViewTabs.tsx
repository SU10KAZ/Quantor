'use client';

import type { FacadeElementV2, FacadeViewRead, FacadeViewTakeoff } from '@quantor/api-client';
import { useState, type FC } from 'react';

import { cx } from '@/components/ui';
import { EMPTY, markOrEmpty, mmOrEmpty } from '@/lib/cad/facades';
import {
  elementsOfKinds,
  facadeAreaTotals,
  FINISH_KINDS,
  OPENING_KINDS,
  type IFacadeElementRef,
} from '@/lib/cad/facades-v2';
import {
  FACADE_ITEM_STATUS_LABELS,
  FACADE_KIND_LABELS,
  facadeIssueText,
  facadeSystemText,
} from '@/lib/cad/facades-v2-queries';
import { formatNumber } from '@/lib/cad/view-format';

const TH = 'px-[var(--s-2)] py-[var(--s-1)] text-left font-medium';
const TD = 'tabular mono px-[var(--s-2)] py-[var(--s-1)]';
const TEXT_TD = 'px-[var(--s-2)] py-[var(--s-1)]';
const SCROLL = 'max-h-[320px] overflow-auto overscroll-contain';
const HINT = 'text-xs text-muted';

/** Окна прежнего разбора: высоты от ±0,000, положение от оси `axis_from`. */
export const FacadeWindowsTable: FC<{
  readonly view: Pick<FacadeViewRead, 'windows' | 'axis_from'>;
}> = ({ view }) => (
  <div className="overflow-x-auto">
    <table className="w-full text-micro" aria-label="Окна вида">
      <thead>
        <tr className="text-muted">
          <th className={TH}>Низ, мм</th>
          <th className={TH}>Верх, мм</th>
          <th className={TH}>Ширина, мм</th>
          <th className={TH}>От оси {view.axis_from ?? EMPTY}, мм</th>
        </tr>
      </thead>
      <tbody>
        {view.windows.map((window, index) => (
          <tr key={index} data-testid="facade-window">
            <td className={TD}>{mmOrEmpty(window.z_bottom_mm)}</td>
            <td className={TD}>{mmOrEmpty(window.z_top_mm)}</td>
            <td className={TD}>{mmOrEmpty(window.width_mm)}</td>
            <td className={TD}>
              {mmOrEmpty(window.u0_mm)}–{mmOrEmpty(window.u1_mm)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  </div>
);

export const FacadeFloorsList: FC<{ readonly floors: FacadeViewRead['floors'] }> = ({ floors }) => (
  <ul className="m-0 flex list-none flex-col gap-[var(--s-1)] p-0 text-micro">
    {floors.map((floor, index) => (
      <li key={`${floor.label}:${index}`} data-testid="facade-floor">
        {floor.label} · отметка {markOrEmpty(floor.mark_mm ?? floor.label_z_mm)}
      </li>
    ))}
  </ul>
);

interface IElementsTableProps {
  readonly label: string;
  readonly viewId: string;
  readonly elements: readonly FacadeElementV2[];
  readonly activeElement: IFacadeElementRef | null;
  readonly onSelectElement?: (element: IFacadeElementRef | null) => void;
}

const ElementsTable: FC<IElementsTableProps> = ({
  label,
  viewId,
  elements,
  activeElement,
  onSelectElement,
}) => (
  <div className={SCROLL}>
    <table className="w-full text-micro" aria-label={label}>
      <thead>
        <tr className="text-muted">
          <th className={TH}>Элемент</th>
          <th className={TH}>Отделка</th>
          <th className={TH}>Этаж</th>
          <th className={TH}>Низ, мм</th>
          <th className={TH}>Верх, мм</th>
          <th className={TH}>Ширина, мм</th>
          <th className={TH}>Статус</th>
        </tr>
      </thead>
      <tbody>
        {elements.map((element) => {
          const active =
            activeElement?.viewId === viewId && activeElement.elementId === element.element_id;
          const name = FACADE_KIND_LABELS[element.element_kind];
          return (
            <tr
              key={element.element_id}
              data-testid="facade-element"
              className={cx(active && 'bg-accent-soft')}
            >
              <td className={TEXT_TD}>
                {onSelectElement ? (
                  <button
                    type="button"
                    aria-pressed={active}
                    title="Выделить на листе"
                    onClick={() =>
                      onSelectElement(active ? null : { viewId, elementId: element.element_id })
                    }
                    className="min-h-[28px] cursor-pointer text-left text-accent hover:underline max-md:min-h-[44px]"
                  >
                    {name}
                  </button>
                ) : (
                  name
                )}
              </td>
              <td className={TEXT_TD}>
                {element.material_label || facadeSystemText(element.system)}
              </td>
              <td className={TD}>{element.floor ?? EMPTY}</td>
              <td className={TD}>{mmOrEmpty(element.z_bottom_mm)}</td>
              <td className={TD}>{mmOrEmpty(element.z_top_mm)}</td>
              <td className={TD}>{mmOrEmpty(element.width_mm)}</td>
              <td className={TEXT_TD}>
                {FACADE_ITEM_STATUS_LABELS[element.status ?? 'candidate']}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  </div>
);

const MarksList: FC<{ readonly marks: FacadeViewRead['marks'] }> = ({ marks }) => (
  <p className={HINT}>
    Отметки: {marks.map((mark) => `${mark.text}${mark.used ? '' : ' (не учтена)'}`).join('; ')}
  </p>
);

const AreasTab: FC<{ readonly takeoff: FacadeViewTakeoff | null }> = ({ takeoff }) => {
  if (takeoff === null) {
    return (
      <p className={HINT}>Площади считаются у принятого векторного вида, привязанного к зданию.</p>
    );
  }
  const totals = facadeAreaTotals([takeoff]);
  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-2)]">
      <div className="overflow-x-auto">
        <table className="w-full text-micro" aria-label="Площади вида">
          <thead>
            <tr className="text-muted">
              <th className={TH}>Отделка</th>
              <th className={TH}>Брутто, м²</th>
              <th className={TH}>Вычет, м²</th>
              <th className={TH}>Нетто, м²</th>
            </tr>
          </thead>
          <tbody>
            {totals.rows.map((row) => (
              <tr key={row.key}>
                <td className={TEXT_TD}>
                  {FACADE_KIND_LABELS[row.kind]}, {facadeSystemText(row.system)}
                </td>
                <td className={TD}>{formatNumber(row.grossM2)}</td>
                <td className={TD}>{formatNumber(row.deductedM2)}</td>
                <td className={TD}>{formatNumber(row.netM2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className={HINT}>Без отделки: {formatNumber(totals.unclassifiedM2, 2, 'м²')}</p>
      {takeoff.warnings.length > 0 && (
        <ul className="m-0 flex flex-col gap-[var(--s-1)] pl-[var(--s-5)] text-xs text-warning">
          {takeoff.warnings.map((code) => (
            <li key={code}>{facadeIssueText(code)}</li>
          ))}
        </ul>
      )}
    </div>
  );
};

type TabKey = 'openings' | 'finish' | 'levels' | 'areas';

const TABS: readonly (readonly [TabKey, string])[] = [
  ['openings', 'Окна и витражи'],
  ['finish', 'Облицовка и пояски'],
  ['levels', 'Отметки и этажи'],
  ['areas', 'Площади (брутто/вычет/нетто)'],
];

interface ICadFacadeViewTabsProps {
  readonly view: FacadeViewRead;
  readonly takeoff: FacadeViewTakeoff | null;
  readonly activeElement: IFacadeElementRef | null;
  readonly onSelectElement?: (element: IFacadeElementRef | null) => void;
}

/**
 * Состав вида с оболочкой фасада. Закрыт по умолчанию и до открытия не рисуется: на одном виде бывают
 * сотни элементов.
 */
export const CadFacadeViewTabs: FC<ICadFacadeViewTabsProps> = ({
  view,
  takeoff,
  activeElement,
  onSelectElement,
}) => {
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<TabKey>('openings');
  const openings = elementsOfKinds(view, OPENING_KINDS);
  const finish = elementsOfKinds(view, FINISH_KINDS);
  const table = (label: string, elements: readonly FacadeElementV2[]) => (
    <ElementsTable
      label={label}
      viewId={view.id}
      elements={elements}
      activeElement={activeElement}
      onSelectElement={onSelectElement}
    />
  );

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-2)]">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="min-h-[32px] cursor-pointer text-left text-xs text-muted hover:text-text max-md:min-h-[44px]"
      >
        <span aria-hidden="true">{open ? '▾' : '▸'}</span> Состав вида
      </button>
      {open && (
        <>
          <div role="group" aria-label="Состав вида" className="flex flex-wrap gap-[var(--s-2)]">
            {TABS.map(([key, label]) => (
              <button
                key={key}
                type="button"
                aria-pressed={tab === key}
                onClick={() => setTab(key)}
                className={cx(
                  'press min-h-[28px] rounded-full border px-[var(--s-4)] text-micro max-md:min-h-[44px]',
                  tab === key
                    ? 'border-accent bg-accent-soft font-medium text-accent'
                    : 'border-border-control text-muted hover:text-text',
                )}
              >
                {label}
              </button>
            ))}
          </div>
          {tab === 'openings' && openings.length > 0 && table('Окна и витражи вида', openings)}
          {tab === 'openings' && openings.length === 0 && view.windows.length > 0 && (
            <FacadeWindowsTable view={view} />
          )}
          {tab === 'openings' && openings.length === 0 && view.windows.length === 0 && (
            <p className={HINT}>Окон и витражей на виде не найдено.</p>
          )}
          {tab === 'finish' &&
            (finish.length > 0 ? (
              table('Облицовка и пояски вида', finish)
            ) : (
              <p className={HINT}>Зон облицовки на виде не найдено.</p>
            ))}
          {tab === 'levels' && view.floors.length > 0 && <FacadeFloorsList floors={view.floors} />}
          {tab === 'levels' && view.marks.length > 0 && <MarksList marks={view.marks} />}
          {tab === 'levels' && view.floors.length === 0 && view.marks.length === 0 && (
            <p className={HINT}>Отметок и этажей на виде не найдено.</p>
          )}
          {tab === 'areas' && <AreasTab takeoff={takeoff} />}
        </>
      )}
    </div>
  );
};
