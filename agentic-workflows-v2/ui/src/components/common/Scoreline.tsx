import type { ReactNode } from "react";
import { Link } from "react-router-dom";

export interface ScorelineItem {
  /** Sentence-case metric name, e.g. "Total runs". */
  readonly label: string;
  /** The value — a number/string, or `<NoData />` when there is none. */
  readonly value: ReactNode;
  /** Unit rendered smaller after the value (e.g. "%"). */
  readonly unit?: string;
  /** When set, the whole cell is a link to the metric's source page. */
  readonly to?: string;
}

interface ScorelineProps {
  items: readonly ScorelineItem[];
  /** Accessible name of the band (e.g. "run statistics"). */
  label: string;
  className?: string;
}

const CELL = "flex min-w-0 flex-col gap-2 py-4";

/**
 * Evidence scoreline (design system §11.1): the page's few headline metrics
 * as aligned columns between two hairline rules — no boxed KPI cards, no
 * accent rail. Values use tabular numerals; a missing value is `<NoData />`
 * (an em dash plus "no data" for screen readers), never a fabricated 0.
 */
export default function Scoreline({ items, label, className = "" }: Readonly<ScorelineProps>) {
  // Two metrics stay side by side at every width (ruled between them);
  // three reflow to two-over-one on phones so wide counts fit without
  // overflow, then expand to three ruled columns from sm up; four collapse
  // to two columns on phones, unruled.
  const isThree = items.length === 3;
  let cols = "grid-cols-2 sm:grid-cols-3";
  let pad = "px-1 sm:px-5 sm:first:pl-0";
  if (items.length >= 4) cols = "grid-cols-2 sm:grid-cols-4";
  else if (items.length === 2) {
    cols = "grid-cols-2";
    pad = "px-4 first:pl-0 sm:px-5 sm:first:pl-0";
  }
  return (
    <section
      aria-label={label}
      className={`grid ${cols} border-y border-el-divider ${
        items.length === 2 ? "divide-x" : "sm:divide-x"
      } divide-el-divider-soft ${className}`}
    >
      {items.map((item, index) => {
        let cellLayout = pad;
        if (isThree) {
          if (index === 0) {
            cellLayout = "border-r border-el-divider-soft pr-4 pl-0 sm:border-r-0 sm:px-5 sm:first:pl-0";
          } else if (index === 1) {
            cellLayout = "pl-4 pr-0 sm:px-5";
          } else {
            cellLayout = "col-span-2 border-t border-el-divider-soft px-0 sm:col-span-1 sm:border-t-0 sm:px-5";
          }
        }
        const body = (
          <>
            <span className="flex items-center justify-between gap-2 text-xs font-medium text-el-muted">
              {item.label}
              {item.to ? (
                <span aria-hidden="true" className="text-el-muted">
                  →
                </span>
              ) : null}
            </span>
            <span className="truncate font-display text-2xl font-semibold leading-none tracking-[-0.5px] tabular-nums text-el-ink sm:text-[32px]">
              {item.value}
              {item.unit ? (
                <span className="ml-0.5 text-base text-el-muted sm:text-[20px]">{item.unit}</span>
              ) : null}
            </span>
          </>
        );
        return item.to ? (
          <Link
            key={item.label}
            to={item.to}
            className={`${CELL} ${cellLayout} focus-ring-inset transition-colors hover:bg-el-hover`}
          >
            {body}
          </Link>
        ) : (
          <div key={item.label} className={`${CELL} ${cellLayout}`}>
            {body}
          </div>
        );
      })}
    </section>
  );
}
