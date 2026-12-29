import { useRef } from "react";
import { useSearchParams } from "react-router-dom";
import { ArrowLeft } from "lucide-react";
import { Button } from "../ui/button";
import type { ReactNode } from "react";
import type {
  EvaluationDatasetOption,
  EvaluationDatasetsResponse,
  EvaluationSetOption,
} from "../../api/types";
import SampleIndexGrid from "./SampleIndexGrid";
import DatasetDetailPane from "./DatasetDetailPane";

interface DatasetBrowserProps {
  datasets: EvaluationDatasetsResponse;
}

type SelectedSource = "repository" | "local" | null;

interface ResolvedLinkedDataset {
  source: "repository" | "local";
  dataset: EvaluationDatasetOption;
}

function resolveLinkedDataset(
  datasets: EvaluationDatasetsResponse,
  datasetId: string
): ResolvedLinkedDataset | null {
  const repoMatch = datasets.repository.find((d) => d.id === datasetId);
  if (repoMatch) return { source: "repository", dataset: repoMatch };
  const localMatch = datasets.local.find((d) => d.id === datasetId);
  if (localMatch) return { source: "local", dataset: localMatch };
  return null;
}

function SectionLabel({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <div className="border-b border-el-divider-soft bg-el-subtle px-3 py-1.5 text-micro font-semibold uppercase tracking-wider text-el-muted">
      {children}
    </div>
  );
}

interface DatasetRowProps {
  dataset: EvaluationDatasetOption;
  active: boolean;
  onSelect: (event: React.MouseEvent<HTMLButtonElement>) => void;
}

function DatasetRow({ dataset, active, onSelect }: Readonly<DatasetRowProps>) {
  return (
    <button
      type="button"
      data-testid={`dataset-row-${dataset.id}`}
      aria-pressed={active}
      onClick={onSelect}
      className={`focus-ring-inset relative grid min-h-14 w-full grid-cols-[1fr_auto] items-center gap-2 border-b border-el-divider-soft px-3 py-2 text-left transition-colors hover:bg-el-hover ${
        active ? "bg-el-subtle" : ""
      }`}
    >
      {active && (
        <span
          aria-hidden="true"
          className="absolute inset-y-0 left-0 w-[2px] bg-el-accent-strong"
        />
      )}
      <span className="min-w-0">
        <span className="block truncate text-sm font-medium text-el-ink">
          {dataset.name}
        </span>{" "}
        <span className="block truncate text-xs text-el-muted">
          {dataset.id}
        </span>
      </span>
      {dataset.sample_count != null && (
        <>
          {" "}
          <span className="flex flex-col items-end leading-none">
            <span className="text-sm font-medium tabular-nums text-el-secondary">
              {dataset.sample_count}
            </span>{" "}
            <span className="mt-0.5 text-micro text-el-muted">
              samples
            </span>
          </span>
        </>
      )}
    </button>
  );
}

interface EvalSetDetailPaneProps {
  evalSet: EvaluationSetOption;
  datasets: EvaluationDatasetsResponse;
  onSelectDataset: (
    source: "repository" | "local",
    id: string,
    trigger: HTMLButtonElement
  ) => void;
}

function EvalSetDetailPane({
  evalSet,
  datasets,
  onSelectDataset,
}: Readonly<EvalSetDetailPaneProps>) {
  return (
    <div
      className="flex h-full flex-col overflow-y-auto p-4"
      data-testid="eval-set-detail"
    >
      <div className="border-b border-el-divider-soft pb-3">
        <h2 className="font-display text-lg font-semibold text-el-ink">
          {evalSet.name}
        </h2>
        <div className="mt-0.5 font-mono text-xs text-el-muted">
          {evalSet.id}
        </div>
        <p className="mt-2 text-xs leading-5 text-el-secondary">
          {evalSet.description || "No description provided."}
        </p>
      </div>

      <div className="mt-4">
        <div className="text-micro font-semibold uppercase tracking-wider text-el-muted">
          Linked datasets ({evalSet.datasets.length})
        </div>
        {evalSet.datasets.length === 0 ? (
          <p className="mt-2 text-xs text-el-muted">
            No linked datasets in this evaluation set.
          </p>
        ) : (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {evalSet.datasets.map((datasetId) => {
              const resolved = resolveLinkedDataset(datasets, datasetId);
              if (!resolved) {
                return (
                  <button
                    key={datasetId}
                    type="button"
                    disabled
                    title="Dataset not found in repository or local catalog"
                    className="inline-flex min-h-8 cursor-not-allowed items-center gap-1.5 rounded-sm border border-el-divider-soft bg-el-subtle px-2 py-1 font-mono text-micro text-el-muted opacity-60"
                  >
                    <span>{datasetId}</span>{" "}
                    <span className="font-sans text-micro">missing</span>{" "}
                    <span className="sr-only">(not in catalog)</span>
                  </button>
                );
              }
              return (
                <button
                  key={datasetId}
                  type="button"
                  onClick={(event) =>
                    onSelectDataset(
                      resolved.source,
                      resolved.dataset.id,
                      event.currentTarget
                    )
                  }
                  className="focus-ring inline-flex min-h-8 items-center gap-1.5 rounded-sm border border-el-control-border bg-el-canvas px-2 py-1 font-mono text-micro text-el-ink transition-colors hover:border-el-ink hover:bg-el-hover"
                >
                  <span>{datasetId}</span>{" "}
                  <span className="font-sans text-micro text-el-muted">
                    {resolved.source}
                  </span>
                  <span className="sr-only">, open dataset</span>
                </button>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

export default function DatasetBrowser({ datasets }: Readonly<DatasetBrowserProps>) {
  const [params, setParams] = useSearchParams();
  const datasetTrigger = useRef<HTMLButtonElement | null>(null);
  const sampleTrigger = useRef<HTMLButtonElement | null>(null);
  // Fallback focus targets for selections restored from the URL, where no row
  // was clicked and so no trigger was recorded.
  const catalogPane = useRef<HTMLElement | null>(null);
  const samplePane = useRef<HTMLElement | null>(null);
  const source = params.get("source");
  const selectedSource: SelectedSource = source === "repository" || source === "local" ? source : null;
  const selectedDatasetId = selectedSource && datasets[selectedSource].some((dataset) => dataset.id === params.get("dataset"))
    ? params.get("dataset") : null;
  const evalSetParam = params.get("eval_set");
  const selectedEvalSet =
    !selectedDatasetId && evalSetParam
      ? datasets.eval_sets.find((es) => es.id === evalSetParam) ?? null
      : null;
  const sample = params.get("sample");
  const selectedSampleIndex = selectedDatasetId && sample !== null && /^\d+$/.test(sample) && Number.isSafeInteger(Number(sample))
    ? Number(sample) : null;
  const hasMiddleSelection = Boolean(selectedDatasetId || selectedEvalSet);

  function selectDataset(source: SelectedSource, id: string, trigger: HTMLButtonElement) {
    datasetTrigger.current = trigger;
    setParams((previous) => {
      const next = new URLSearchParams(previous);
      next.set("source", source!);
      next.set("dataset", id);
      next.delete("eval_set");
      next.delete("sample");
      return next;
    });
  }

  function selectEvalSet(evalSetId: string, trigger: HTMLButtonElement) {
    datasetTrigger.current = trigger;
    setParams((previous) => {
      const next = new URLSearchParams(previous);
      next.set("eval_set", evalSetId);
      next.delete("source");
      next.delete("dataset");
      next.delete("sample");
      return next;
    });
  }

  function goBack(toCatalog: boolean) {
    // Replace, don't push: drilling up should not add a history entry that the
    // browser Back button would then use to reopen what was just dismissed.
    setParams((previous) => {
      const next = new URLSearchParams(previous);
      next.delete("sample");
      if (toCatalog) {
        next.delete("source");
        next.delete("dataset");
        next.delete("eval_set");
      }
      return next;
    }, { replace: true });
    requestAnimationFrame(() => {
      const trigger = (toCatalog ? datasetTrigger : sampleTrigger).current;
      (trigger ?? (toCatalog ? catalogPane : samplePane).current)?.focus();
    });
  }

  return (
    <div
      className="flex h-full min-h-80 min-w-0 border-y border-el-divider bg-el-surface"
      onKeyDown={(event) => {
        if (event.key === "Escape" && hasMiddleSelection) {
          event.stopPropagation();
          goBack(selectedSampleIndex === null);
        }
      }}
    >
      {/* Left pane — dataset list */}
      <section
        ref={catalogPane}
        tabIndex={-1}
        aria-label="Dataset catalog"
        className={`min-w-0 flex-1 overflow-y-auto lg:w-1/4 lg:flex-none lg:border-r lg:border-el-divider ${hasMiddleSelection ? "hidden lg:block" : "block"}`}
      >
        {datasets.repository.length > 0 && (
          <div>
            <SectionLabel>repository · {datasets.repository.length}</SectionLabel>
            {datasets.repository.map((ds) => (
              <DatasetRow
                key={ds.id}
                dataset={ds}
                active={
                  selectedSource === "repository" && selectedDatasetId === ds.id
                }
                onSelect={(event) => selectDataset("repository", ds.id, event.currentTarget)}
              />
            ))}
          </div>
        )}

        {datasets.local.length > 0 && (
          <div>
            <SectionLabel>local · {datasets.local.length}</SectionLabel>
            {datasets.local.map((ds) => (
              <DatasetRow
                key={ds.id}
                dataset={ds}
                active={selectedSource === "local" && selectedDatasetId === ds.id}
                onSelect={(event) => selectDataset("local", ds.id, event.currentTarget)}
              />
            ))}
          </div>
        )}

        {datasets.eval_sets.length > 0 && (
          <div>
            <SectionLabel>eval sets · {datasets.eval_sets.length}</SectionLabel>
            {datasets.eval_sets.map((es) => {
              const active = selectedEvalSet?.id === es.id;
              return (
                <div
                  key={es.id}
                  className={`relative border-b border-el-divider-soft transition-colors ${
                    active ? "bg-el-subtle" : ""
                  }`}
                >
                  {active && (
                    <span
                      aria-hidden="true"
                      className="absolute inset-y-0 left-0 w-[2px] bg-el-accent-strong"
                    />
                  )}
                  <button
                    type="button"
                    data-testid={`eval-set-row-${es.id}`}
                    aria-pressed={active}
                    onClick={(event) => selectEvalSet(es.id, event.currentTarget)}
                    className="focus-ring-inset block w-full px-3 pt-2 pb-1 text-left transition-colors hover:bg-el-hover"
                  >
                    <span className="block truncate font-mono text-micro text-el-ink">
                      {es.name}
                    </span>{" "}
                    <span className="block text-xs text-el-muted">
                      {es.datasets.length} linked datasets
                    </span>
                  </button>
                  {es.datasets.length > 0 && (
                    <div className="flex flex-wrap gap-1 px-3 pb-2">
                      {es.datasets.map((d) => {
                        const resolved = resolveLinkedDataset(datasets, d);
                        if (!resolved) {
                          return (
                            <button
                              key={d}
                              type="button"
                              disabled
                              title="Dataset not found in repository or local catalog"
                              className="inline-flex cursor-not-allowed items-center rounded-sm bg-el-subtle px-1.5 py-px font-mono text-micro text-el-muted opacity-60"
                            >
                              {d}{" "}
                              <span className="sr-only">(not in catalog)</span>
                            </button>
                          );
                        }
                        return (
                          <button
                            key={d}
                            type="button"
                            onClick={(event) =>
                              selectDataset(
                                resolved.source,
                                resolved.dataset.id,
                                event.currentTarget
                              )
                            }
                            className="focus-ring inline-flex items-center rounded-sm bg-el-hover px-1.5 py-px font-mono text-micro text-el-secondary transition-colors hover:bg-el-subtle hover:text-el-ink"
                          >
                            {d}
                            <span className="sr-only">, open dataset</span>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {datasets.repository.length === 0 &&
          datasets.local.length === 0 &&
          datasets.eval_sets.length === 0 && (
            <div className="px-3 py-4 text-xs text-el-muted">
              No datasets found. Add a dataset, then reload this page.
            </div>
          )}
      </section>

      {/* Middle pane — sample index or evaluation set detail */}
      <section
        ref={samplePane}
        tabIndex={-1}
        aria-label="Dataset samples"
        className={`min-w-0 flex-1 flex-col lg:flex lg:w-1/3 lg:flex-none lg:border-r lg:border-el-divider ${hasMiddleSelection && selectedSampleIndex === null ? "flex" : "hidden"}`}
      >
        <div className="border-b border-el-divider-soft p-2 lg:hidden">
          <Button variant="ghost" onClick={() => goBack(true)}><ArrowLeft aria-hidden="true" />All datasets</Button>
        </div>
        <div className="min-h-0 flex-1">
        {selectedSource && selectedDatasetId ? (
          <SampleIndexGrid
            key={`${selectedSource}:${selectedDatasetId}`}
            datasetSource={selectedSource}
            datasetId={selectedDatasetId}
            selectedIndex={selectedSampleIndex}
            onSelect={(index, trigger) => {
              sampleTrigger.current = trigger;
              setParams((previous) => { const next = new URLSearchParams(previous); next.set("sample", String(index)); return next; });
            }}
          />
        ) : selectedEvalSet ? (
          <EvalSetDetailPane
            evalSet={selectedEvalSet}
            datasets={datasets}
            onSelectDataset={selectDataset}
          />
        ) : (
          <div className="flex h-full items-center justify-center text-xs text-el-muted">
            Select a dataset to inspect its samples.
          </div>
        )}
      </div>

      </section>
      {/* Narrow screens show one level at a time; desktop keeps the selection visible. */}
      <section aria-label="Sample detail" className={`min-w-0 flex-1 flex-col lg:flex ${selectedSampleIndex !== null ? "flex" : "hidden"}`}>
        <div className="border-b border-el-divider-soft p-2 lg:hidden">
          <Button variant="ghost" onClick={() => goBack(false)}><ArrowLeft aria-hidden="true" />Back to samples</Button>
        </div>
        <div className="min-h-0 flex-1">
        {selectedSource && selectedDatasetId && selectedSampleIndex !== null ? (
          <DatasetDetailPane
            datasetSource={selectedSource}
            datasetId={selectedDatasetId}
            sampleIndex={selectedSampleIndex}
          />
        ) : (
          <div className="flex h-full items-center justify-center text-xs text-el-muted">
            Select a sample to inspect its evidence.
          </div>
        )}
        </div>
      </section>
    </div>
  );
}
