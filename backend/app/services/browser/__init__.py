"""浏览器能力：octop-browser 的宿主适配层。

三个文件，责任不重叠：

- `profiles` —— profile（= 登录态）的名字与目录，隔离的唯一定义点；
- `sessions` —— 进程内会话租约：一个 profile 至多一个 `BrowserSession`，探活与回收；
- `tools`    —— `browser.*` 工具的规格、注册与执行。

上游 `octop-browser` 只负责 CDP 与动作；「谁的 profile、活多久、截图算谁的产物」
都由这里决定，见 `docs/features/tools/browser-automation.md`。
"""
