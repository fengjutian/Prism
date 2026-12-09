/**
 * 设计系统入口（`@ui`）。
 *
 * 这里只导出**不依赖业务**的组件：基础控件（kit）、内置头像（BuiltinAvatar / DiceAvatar）。
 * 依赖 api / stores / preferences 的组件属于应用层，放在 `@shared/app`。
 *
 * 用法：`import {Button, Empty} from "@ui";`
 * 注意：`kit`、`controls`、`shadcn` 三者有同名导出（Button/Dialog/Input），
 * 所以 controls 与 shadcn 不并入本入口，需要时按 `@ui/controls`、`@ui/shadcn` 引用。
 */
export * from "./kit";
export * from "./BuiltinAvatar";
export * from "./DiceAvatar";
