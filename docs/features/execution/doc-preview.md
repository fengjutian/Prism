# 产物在线预览（docx → Markdown）

把执行器产出的 Word 文档转成 Markdown，让界面能直接看到内容，不用下载再打开。

移植自 Octop 的 `doc_edit`（MIT License, Copyright (c) Octop contributors），
原始路径：`src/octop/infra/utils/doc_edit.py`。

## 1. 为什么需要它

`office.exec` 生成的 `.docx` 之前只有一个下载链接。用户要看到内容，
得先下载、用 Word 打开——在浏览器里改一句提示词都得绕一圈。

预览接口把这一步补上：**产物 id 进，Markdown 出**。

## 2. 接口

```
GET /api/v1/artifacts/{artifact_id}/preview
```

```json
{
  "artifact_id": "art_xxx",
  "filename": "report.docx",
  "format": "docx",
  "markdown": "# 季度报告\n\n..."
}
```

- 权限：与产物列表一致（`read`）。
- 产物不存在或文件已被清理 → 404。
- 格式不支持 → 422（附一句人话：目前只支持 Word 文档）。
- 服务端没装 `python-docx` → **422，不是 500**。「装个依赖就好了」
  不该以崩溃的形式出现。
- 文档本身损坏 → 422，说明转换失败。

图片产物不走这个接口：位图（png/jpg/jpeg/webp/gif/bmp）由
`GET /api/v1/artifacts/{artifact_id}/content` 原样内联返回（真实 `image/*` +
`inline`），界面直接当缩略图/大图渲染，不需要转换成 Markdown。
SVG 不在此列——它能带脚本，只能下载。

## 3. 转换器的形态

`backend/app/services/artifacts/doc_edit.py` 是一张**转换器注册表**：

```python
@register_doc_converter(extensions=(".docx",), language="markdown")
class DocxConverter:
    @staticmethod
    def to_markdown(data: bytes) -> str: ...
    @staticmethod
    def from_markdown(markdown: str) -> bytes: ...
```

以后要支持别的格式，只要加一个转换器类 + 注册一行，
API 端点、预览界面与保存路由都是通用的，不会跟着变。

对外入口：

| 函数 | 用途 |
| --- | --- |
| `preview_markdown(data, filename)` | 产物字节 → Markdown；不支持/缺依赖返回 `None` |
| `markdown_to_document(markdown, filename)` | Markdown → 产物字节（写回） |
| `is_previewable(filename)` | 这个文件名能不能预览 |
| `supported_extensions()` | **当前可用**的扩展名（依赖就绪的） |
| `editable_doc_extensions()` | **登记过**的扩展名（不管依赖） |
| `docx_available()` | python-docx 在不在 |

### python-docx 是可选依赖

后端进程里**默认可能没有** `python-docx`（Office 能力在执行器镜像里）。
因此：

- 模块导入时用 `importlib.util.find_spec` 探测，**不真正 import**——
  模块永远能被 import，不会拖慢后端启动。
- 依赖缺失时 `get_doc_converter()` 返回 `None`，预览接口回 422。

（`backend/requirements.txt` 里已经钉了 `python-docx==1.2.0`，所以标准部署是有的；
这里写的是「万一没有」那条路径。缺依赖时会在
[降级登记表](../operations/graceful-degradation.md) 里显示为 `degraded`，
恢复命令就是那一条 `pip install`。）

## 4. 格式取舍（沿用上游，没擅自增强）

Markdown 往返保留：标题、粗体/斜体/行内代码、无序与有序列表、管道表格、
引用块、围栏代码块。

按设计简化或丢弃：

- **颜色、字体、页面布局**：丢弃；
- **图片**：丢弃；
- **围栏代码块在 docx → Markdown 方向**：降级成行内代码（等宽段落）——
  docx 本身没有「围栏」这个概念，这是有意的近似，不是 bug；
- **链接**：只保留显示文本。

这些取舍是上游定的，我们照搬并在这里写明：**预览是「看内容」，不是「看版面」**。
要看版面用 `office-documents` 技能的页面预览（LibreOffice 转 PDF + PNG）。

## 5. 实现位置

| 内容 | 位置 |
| --- | --- |
| 转换器与注册表 | `backend/app/services/artifacts/doc_edit.py` |
| 预览接口 | `backend/app/api/v1/tools/artifacts.py`（`preview_artifact`） |
| 响应模型 | `backend/app/schemas/dto.py`（`ArtifactPreviewRead`） |

## 6. 测试

`backend/tests/storage/test_doc_edit.py`：注册表行为（按扩展名找、大小写不敏感、未知扩展名返回 None）、
依赖缺失时的降级路径、docx → Markdown → docx 往返（标题/列表/表格/代码块还在）。

## 7. Octop 许可

本功能移植自 Octop（MIT License, Copyright (c) Octop contributors）：

- `src/octop/infra/utils/doc_edit.py` → `backend/app/services/artifacts/doc_edit.py`

MIT License，详见 `Octop/LICENSE`。
