import {Component, type ErrorInfo, type ReactNode} from "react";

interface Props {
  /** 出问题时展示什么——调用方给的是内置渲染器，所以降级后仍然可读。 */
  fallback: ReactNode;
  /** 出错时回抛给上层记录（可选）。 */
  onError?: (error: Error, info: ErrorInfo) => void;
  children: ReactNode;
}

interface State {
  failed: boolean;
}

/**
 * 插件界面的错误边界。
 *
 * 插件前端是**第三方代码**，跑在宿主 React 树里：它 throw、它渲染出非法结构、
 * 它引用了不存在的组件，都会在渲染阶段炸掉。没有边界的话，一个坏插件会让
 * 整段对话白屏——而用户只是想看一个工具结果。
 */
export class PluginUiBoundary extends Component<Props, State> {
  override state: State = {failed: false};

  static getDerivedStateFromError(): State {
    return {failed: true};
  }

  override componentDidCatch(error: Error, info: ErrorInfo): void {
    console.warn("[plugin-ui] 渲染失败，已退回默认视图", error, info.componentStack);
    this.props.onError?.(error, info);
  }

  override render(): ReactNode {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}
