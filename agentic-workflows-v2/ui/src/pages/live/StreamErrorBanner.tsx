import { CircleAlert, RotateCw, WifiOff } from "lucide-react";
import type { describeStreamError } from "../../lib/apiErrors";

type StreamErrorCopy = ReturnType<typeof describeStreamError>;

/** Human copy for a stream failure, with a Reconnect action when it helps. */
export default function StreamErrorBanner({
  streamError,
  isConnectionLoss,
  reconnect,
}: Readonly<{
  streamError: StreamErrorCopy;
  isConnectionLoss: boolean;
  reconnect: (() => void) | undefined;
}>) {
  return (
    <div
      role="alert"
      className={`flex flex-wrap items-start gap-x-3 gap-y-2 border-b px-4 py-2.5 text-xs ${
        isConnectionLoss
          ? "border-el-warning bg-el-warning-soft text-el-warning"
          : "border-el-danger bg-el-danger-soft text-el-danger"
      }`}
    >
      {isConnectionLoss ? (
        <WifiOff aria-hidden="true" className="mt-0.5 size-4 flex-none" />
      ) : (
        <CircleAlert aria-hidden="true" className="mt-0.5 size-4 flex-none" />
      )}
      <div className="min-w-0 flex-1 space-y-0.5 leading-5">
        <p className="font-semibold">{streamError.summary}</p>
        <p className="text-el-ink">
          {streamError.validity} {streamError.remedy}
        </p>
        {streamError.detail ? (
          <details className="text-el-secondary">
            <summary className="focus-ring inline-flex min-h-9 cursor-pointer items-center rounded-sm">
              Show details
            </summary>
            <code className="block whitespace-pre-wrap break-words font-mono text-micro">
              {streamError.detail}
            </code>
          </details>
        ) : null}
      </div>
      {isConnectionLoss && reconnect ? (
        <button
          type="button"
          onClick={reconnect}
          className="focus-ring inline-flex min-h-9 flex-none items-center gap-1.5 rounded-md border border-el-warning-control-border px-3 font-medium text-el-warning transition-colors hover:bg-el-warning/10"
        >
          <RotateCw aria-hidden="true" className="size-3.5" />
          Reconnect
        </button>
      ) : null}
    </div>
  );
}
