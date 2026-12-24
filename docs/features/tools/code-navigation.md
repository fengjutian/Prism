# 授权项目代码导航

在桌面端选择工作目录并授予读取权限，使用 local_directory.glob 筛选文件，再把相对路径列表传给以下只读工具。无需本机 Shell、Docker 或项目依赖。新版后端需要安装 requirements-core.txt 中的 Tree-sitter 解析器。

| 工具 | 参数示例 | 用途 |
| --- | --- | --- |
| code.symbols | `{"paths":["src/app.tsx","src/api.ts"]}` | 列出主要声明、所在文件、限定名和起止行 |
| code.definition | `{"paths":["src/store.py"],"symbol":"Store.load"}` | 按裸名或限定名精确匹配声明，保留同名候选 |
| code.references | `{"paths":["src/store.py","src/main.py"],"symbol":"load"}` | 查找同名标识符的候选引用，返回所在作用域和访问对象 |
| code.syntax_check | `{"paths":["src/app.tsx"]}` | 查看解析器报告的缺失节点、语法错误位置 |

支持 UTF-8 Python、JavaScript、JSX、TypeScript、TSX 文件。每次 1 至 32 个文件，每文件最多 128 KiB，默认返回 50 条，limit 上限为 100。行号和列号从 1 开始，列按 UTF-8 字节计算。遇到不可读文件时整次调用失败，不会自动切换到其他目录。

符号列表覆盖常见具名函数、类、方法、变量和类型声明。引用按语法节点匹配，排除注释与普通字符串。可用 scope 限定引用所在的具名作用域，例如 Store.load。结果不会自动解析跨文件导入、动态调用、别名或类型继承，同名引用需根据文件、作用域和接收对象复核。语法检查不执行类型检查和测试。
