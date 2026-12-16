# @prism/ui

## 组件演示和验证

在 `frontend` 目录执行。

```sh
npm ci
npm run ui:verify
npm run ui:demo
npm test -- packages/ui/src
```

演示页位于 `/packages/ui/demo/`，直接使用构建后的 `@prism/ui` 公共入口。修改组件后重新构建即可预览。页面可切换三套主题和组件内置语言，也可操作表单、排序、加载态和弹窗。

PR 的 `ui-visual` 检查用同一个演示页和 Chromium 对比目标分支提交与候选提交的包，覆盖亮色桌面、深色桌面、午夜色移动端和打开的弹窗。检查会上传前后截图及同尺寸差异图。维护者确认当前提交的视觉差异符合预期后，可以添加 `ui-visual-approved` 标签重新运行检查。后续提交涉及 UI 时，应移除标签并重新审查。修改对比场景时，保持对目标分支的公共 API 兼容。

本地可以启动两个已构建版本的 Vite 服务器，再执行 `python frontend/e2e/ui_visual.py <基线演示地址> <候选演示地址> <输出目录>`。需要 Pillow、Playwright 和它的 Chromium。同一次对比应使用同一台机器和浏览器。

## 版本与分发

- 对外消费入口以 `package.json` 的 `exports` 为准。组件统一从 `@prism/ui` 导入，消费者显式引入 `@prism/ui/style.css`。
- 记录公共 API、主题变量、默认交互和可见样式的变更到 [CHANGELOG.md](./CHANGELOG.md) 的 Unreleased。兼容修复使用补丁版本，兼容新增使用次版本。0.x 的不兼容变更使用次版本并记录迁移步骤，1.x 起使用主版本。公共 API 的替换应先记录弃用与替代写法。
- 分发前更新版本和变更日志，运行 `npm run ui:verify` 和 UI 测试，确认 CI 与视觉审查结果，再从 `frontend/packages/ui` 执行 `npm pack`。版本号与变更日志标题应一致。
- 包目前保持 `private: true`，供仓库内部使用和按需分发 tarball。启用注册表发布需要单独评审包名、访问权限和发布流程。
