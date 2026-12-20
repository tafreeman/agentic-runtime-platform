import type { ModelPackCreateRequest } from "../../../api/types";
import { Button } from "../../ui/button";
import { Input } from "../../ui/input";

export interface CreatePackDraft {
  id: string;
  name: string;
  description: string;
  source: ModelPackCreateRequest["source"];
}

interface CreatePackFormProps {
  draft: CreatePackDraft;
  onChange: (updater: (prev: CreatePackDraft) => CreatePackDraft) => void;
  onSubmit: (request: ModelPackCreateRequest) => void;
  onCancel: () => void;
  isPending: boolean;
  apiDown: boolean;
  describedBy?: string;
}

export function CreatePackForm({
  draft,
  onChange,
  onSubmit,
  onCancel,
  isPending,
  apiDown,
  describedBy,
}: CreatePackFormProps) {
  return (
    <form
      className="grid gap-4 border-y border-el-divider py-6 md:grid-cols-4"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit({
          id: draft.id.trim(),
          name: draft.name.trim(),
          description: draft.description.trim(),
          source: draft.source,
        });
      }}
    >
      <label className="space-y-2 text-xs font-semibold text-el-secondary">
        Stable ID
        <Input
          value={draft.id}
          pattern="[a-z0-9][a-z0-9_-]*"
          required
          onChange={(event) =>
            onChange((prev) => ({ ...prev, id: event.target.value }))
          }
        />
      </label>
      <label className="space-y-2 text-xs font-semibold text-el-secondary">
        Name
        <Input
          value={draft.name}
          required
          onChange={(event) =>
            onChange((prev) => ({ ...prev, name: event.target.value }))
          }
        />
      </label>
      <label className="space-y-2 text-xs font-semibold text-el-secondary">
        Seed from
        <select
          className="h-10 w-full rounded-md border border-el-control-border bg-el-raised px-3 text-[13px] text-el-ink focus-ring focus-visible:border-el-focus"
          value={draft.source}
          onChange={(event) =>
            onChange((prev) => ({
              ...prev,
              source: event.target.value as ModelPackCreateRequest["source"],
            }))
          }
        >
          <option value="effective">Effective routing</option>
          <option value="defaults">Built-in defaults</option>
          <option value="explicit">Empty explicit pack</option>
        </select>
      </label>
      <div className="flex items-end gap-2">
        <Button
          type="submit"
          disabled={isPending || apiDown}
          aria-describedby={describedBy}
        >
          Create version 1
        </Button>
        <Button type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
