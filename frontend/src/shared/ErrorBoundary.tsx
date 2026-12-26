import {Component, type ErrorInfo, type ReactNode} from "react";

type ErrorBoundaryProps = {
  children: ReactNode;
  fallback: ReactNode | ((reset: () => void, error: Error) => ReactNode);
  onError?: (error: Error, info: ErrorInfo) => void;
};

type ErrorBoundaryState = {error: Error | null};

/** 捕获渲染阶段异常，避免单个页面或组件错误拖垮整个应用。 */
export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  override state: ErrorBoundaryState = {error: null};

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {error};
  }

  override componentDidCatch(error: Error, info: ErrorInfo) {
    this.props.onError?.(error, info);
  }

  reset = () => {
    this.setState({error: null});
  };

  override render() {
    if (!this.state.error) return this.props.children;
    return typeof this.props.fallback === "function"
      ? this.props.fallback(this.reset, this.state.error)
      : this.props.fallback;
  }
}
