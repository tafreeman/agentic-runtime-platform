import { Component, type ReactNode } from "react";
import ErrorBanner from "./ErrorBanner";

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
  message: string;
}

/**
 * Route-level error boundary mounted inside `<main id="main-content">`.
 *
 * Isolates render crashes within the active route so the outer shell
 * (`ConsoleHeader`, `Sidebar`, `CliStrip`) stays mounted and interactive.
 * Keyed on `location.pathname` in `App.tsx` so navigating to another route
 * clears the error state automatically without a browser reload.
 */
export default class RouteErrorBoundary extends Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = { hasError: false, message: "" };
  }

  static getDerivedStateFromError(error: unknown): State {
    const message =
      error instanceof Error
        ? error.message
        : "an unexpected error occurred";
    return { hasError: true, message };
  }

  private readonly reset = () => {
    this.setState({ hasError: false, message: "" });
  };

  override render() {
    if (this.state.hasError) {
      return (
        <div className="h-full overflow-y-auto bg-el-canvas">
          <ErrorBanner
            message="This view hit an unexpected error and couldn't be shown."
            dataNote="Your runs, workflows and evaluation results are stored by the API server and are not affected."
            remedy="Try again to remount this view, or switch to another section from the sidebar."
            detail={this.state.message}
            onRetry={this.reset}
            retryLabel="Retry"
            onCta={this.reset}
          />
        </div>
      );
    }
    return this.props.children;
  }
}
