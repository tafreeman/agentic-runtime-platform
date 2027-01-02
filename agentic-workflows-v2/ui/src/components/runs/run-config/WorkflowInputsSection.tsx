import { CircleAlert, X } from "lucide-react";
import type { WorkflowInputSchemaItem } from "../../../api/types";
import { FieldError, useFieldError } from "../../el/FieldError";
import {
  CARD_CLASS,
  CONTROL_CLASS,
  EMPTY_FILE_FIELD,
  FIELD_LABEL_CLASS,
  FILE_INPUT_TYPES,
  fileAccept,
  humanFileSize,
  type FileFieldState,
} from "./shared";

interface FileInputFieldProps {
  id: string;
  input: WorkflowInputSchemaItem;
  value: string;
  state: FileFieldState;
  fieldError?: string | null;
  fieldClass: string;
  onFile: (file: File | null) => void;
  onClear: () => void;
}

/** File picker + preview chip for image/audio/file-typed workflow inputs. */
function FileInputField({
  id,
  input,
  value,
  state,
  fieldError,
  fieldClass,
  onFile,
  onClear,
}: Readonly<FileInputFieldProps>) {
  const showChip = state.meta != null && value !== "";
  const effectiveError = state.error ?? fieldError ?? null;
  const errorBinding = useFieldError(effectiveError);
  return (
    <div className="space-y-1.5">
      <input
        key={`${input.name}-${state.resets}`}
        id={id}
        data-testid={`input-${input.name}`}
        type="file"
        accept={fileAccept(input.type)}
        required={input.required && !value}
        onChange={(event) => onFile(event.target.files?.[0] ?? null)}
        {...errorBinding.controlProps}
        className={fieldClass}
      />
      {showChip && state.meta ? (
        <div
          data-testid={`file-chip-${input.name}`}
          className="flex items-center gap-2 rounded-md border border-el-divider bg-el-surface px-2 py-1"
        >
          {value.startsWith("data:image") ? (
            // Thumbnail of the user's own upload; the alt names the file so
            // the preview is identifiable without seeing it.
            <img
              src={value}
              alt={`${state.meta.name} preview`}
              className="max-h-12 rounded-sm border border-el-divider"
            />
          ) : null}
          <span className="min-w-0 flex-1 truncate font-mono text-micro text-el-ink">
            {state.meta.name}
          </span>
          <span className="flex-none text-xs text-el-muted">
            {humanFileSize(state.meta.size)}
          </span>
          <button
            type="button"
            aria-label={`remove ${input.name}`}
            onClick={onClear}
            className="focus-ring inline-flex size-9 flex-none items-center justify-center rounded-md text-el-muted transition-colors hover:bg-el-hover hover:text-el-danger"
          >
            <X aria-hidden="true" className="size-4" />
          </button>
        </div>
      ) : null}
      <FieldError
        id={errorBinding.errorId}
        className="flex items-start gap-1.5 font-mono text-micro text-el-danger"
      >
        {effectiveError ? (
          <>
            <CircleAlert aria-hidden="true" className="mt-px size-3.5 flex-none" />
            <span>{effectiveError}</span>
          </>
        ) : null}
      </FieldError>
    </div>
  );
}

interface WorkflowInputControlProps {
  id: string;
  input: WorkflowInputSchemaItem;
  value: string;
  fileState: FileFieldState;
  fieldError?: string | null;
  fieldClass: string;
  onChange: (value: string) => void;
  onFile: (file: File | null) => void;
  onClearFile: () => void;
}

function WorkflowInputControl({
  id,
  input,
  value,
  fileState,
  fieldError,
  fieldClass,
  onChange,
  onFile,
  onClearFile,
}: Readonly<WorkflowInputControlProps>) {
  const errorBinding = useFieldError(fieldError);

  if (FILE_INPUT_TYPES.has(input.type ?? "")) {
    return (
      <FileInputField
        id={id}
        input={input}
        value={value}
        state={fileState}
        fieldError={fieldError}
        fieldClass={fieldClass}
        onFile={onFile}
        onClear={onClearFile}
      />
    );
  }
  if (input.enum) {
    return (
      <>
        <select
          id={id}
          data-testid={`input-${input.name}`}
          required={input.required}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          {...errorBinding.controlProps}
          className={fieldClass}
        >
          {!input.required ? <option value="">--</option> : null}
          {input.enum.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
        <FieldError
          id={errorBinding.errorId}
          message={fieldError}
          className="mt-1"
        />
      </>
    );
  }
  if (input.type === "object" || input.type === "array") {
    return (
      <>
        <textarea
          id={id}
          data-testid={`input-${input.name}`}
          required={input.required}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          placeholder={input.description}
          rows={3}
          {...errorBinding.controlProps}
          className={fieldClass}
        />
        <FieldError
          id={errorBinding.errorId}
          message={fieldError}
          className="mt-1"
        />
      </>
    );
  }
  return (
    <>
      <input
        id={id}
        data-testid={`input-${input.name}`}
        required={input.required}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={input.description}
        type={input.type === "number" ? "number" : "text"}
        {...errorBinding.controlProps}
        className={fieldClass}
      />
      <FieldError
        id={errorBinding.errorId}
        message={fieldError}
        className="mt-1"
      />
    </>
  );
}

interface WorkflowInputsSectionProps {
  inputs: WorkflowInputSchemaItem[];
  inputValues: Record<string, string>;
  fileFields: Record<string, FileFieldState>;
  fieldErrors?: Record<string, string>;
  datasetSelected: boolean;
  activeDatasetLabel: string | null;
  sampleText: string;
  onInputChange: (name: string, value: string) => void;
  onFileSelect: (name: string, file: File | null) => void;
  onClearFile: (name: string) => void;
}

export function WorkflowInputsSection({
  inputs,
  inputValues,
  fileFields,
  fieldErrors,
  datasetSelected,
  activeDatasetLabel,
  sampleText,
  onInputChange,
  onFileSelect,
  onClearFile,
}: Readonly<WorkflowInputsSectionProps>) {
  if (inputs.length === 0) return null;

  if (datasetSelected) {
    return (
      <div
        data-testid="dataset-inputs-banner"
        className={`space-y-1.5 px-3 py-2 ${CARD_CLASS}`}
      >
        <div className="font-mono text-micro uppercase tracking-wider text-el-success">
          $ inputs from dataset
        </div>
        <div className="truncate text-xs text-el-muted">
          {activeDatasetLabel} · sample {sampleText}
        </div>
        <div className="flex flex-wrap gap-1.5 pt-1">
          {inputs.map((inp) => (
            <span
              key={inp.name}
              className="rounded-sm border border-el-divider bg-el-canvas px-1.5 py-0.5 text-xs text-el-muted"
            >
              {inp.name}
              {inp.required ? (
                <span className="text-el-faint"> ·ds</span>
              ) : null}
            </span>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div
      data-testid="workflow-inputs"
      className="grid grid-cols-1 gap-2"
    >
      {inputs.map((input) => {
        const id = `workflow-input-${input.name}`;
        const fieldClass = `w-full ${CONTROL_CLASS}`;

        return (
          <div key={input.name}>
            <label
              htmlFor={id}
              className={`mb-1 block ${FIELD_LABEL_CLASS}`}
            >
              {input.name}
              {input.required ? (
                <span className="text-el-danger"> *</span>
              ) : null}
            </label>
            <WorkflowInputControl
              id={id}
              input={input}
              value={inputValues[input.name] ?? ""}
              fileState={fileFields[input.name] ?? EMPTY_FILE_FIELD}
              fieldError={fieldErrors?.[input.name]}
              fieldClass={fieldClass}
              onChange={(value) => onInputChange(input.name, value)}
              onFile={(file) => onFileSelect(input.name, file)}
              onClearFile={() => onClearFile(input.name)}
            />
          </div>
        );
      })}
    </div>
  );
}
