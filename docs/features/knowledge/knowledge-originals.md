# 知识库原件保留（KNOWLEDGE_KEEP_ORIGINALS）

> 对标：Octop 知识库的「原件保留 / 预览 / 重解析」（`infra/knowledge/files.py`）。
> 状态：**已实现**（原件保留 + 下载 + 删除清理）；**默认关**。
> 关联：[knowledge-base-roadmap.md](knowledge-base-roadmap.md) P2、[knowledge-base.md](knowledge-base.md)。

## 1. 问题

上传一个 PDF，平台只留**解析后的文本**：

- 索引成功后 `index_worker` 把暂存文件删掉，原件从此不存在；
- 想「按原件重新解析」（换了 OCR、换了切块策略、解析器修了 bug）没有输入；
- 想核对「模型引用的是不是原文」也没有输入——只能信文本。

`GET /documents/{id}/original` 早就存在，但它读的是**索引暂存区**（`index_jobs.source_path`），
那是「处理中就删」的临时区：索引成功就没了。于是「原件」这件事名不副实。

## 2. 方案

### 2.1 开关与存储

| 配置 | 默认 | 说明 |
|---|---|---|
| `KNOWLEDGE_KEEP_ORIGINALS` | `false` | 打开后上传的原始字节长期保留；关闭时行为与从前一致 |

原件走已有的 `StorageBackend` 协议（与产物、技能包同一套），key：

```text
knowledge/<tenant_id>/<knowledge_base_id>/<document_id>/<sha256 前 16 位><扩展名>
```

- **文件名不进 key**：上传名可能含空格、中文、引号，而 key 要能安全过 `normalize_key`；
  展示名存 `original_name` 列；
- key 含 `document_id`：两份内容相同、名字相同的文档各存各的，删一份不会带走另一份；
- 换文件时先删旧 key 再写新的：内容变了 key 就变了，留着就是永远没人引用的孤儿。

### 2.2 四个字段

`knowledge_documents` 新增（Alembic `a7f3c2d8e901`）：

| 列 | 用途 |
|---|---|
| `original_key` | 存储后端里的 key；空 = 没保留 |
| `original_name` | 上传时的文件名（下载时的 `Content-Disposition`） |
| `original_size` | 字节数 |
| `original_sha256` | `sha256(filename \0 content)`——**带文件名**，改名即视作另一份 |

`has_original` 是模型上的只读属性，DTO 直接带出去，前端据此显示「下载原件」。

### 2.3 三条上传路径都覆盖

新建文档、替换文档、本地目录同步都调用同一个 `originals.store()`。**失败要炸**：
开关打开意味着运维接受了这份存储成本，静默丢原件等于骗人——所以存储写失败会让
整次上传回滚（与暂存区失败同一处理方式）。

### 2.4 下载：优先原件，回落到暂存区

`GET /knowledge-bases/{id}/documents/{doc_id}/original` 的顺序：

1. `original_key` 有值 → `materialize()`（S3/WebDAV 后端会先落到本地缓存）；
2. 否则找最后一个成功的索引任务，读它的 `source_path`（老文档兼容）；
3. 都没有 → 404。

分级与水印逻辑原样保留：`?preview=1` 是平台内受控查看（不嵌水印、不受 L3/L4 下载闸门），
不带它走 `sensitivity.guard_download()` 并嵌不可见水印。

### 2.5 删除即清理

`delete_document()`（三条删除路径——删文档、删文件夹、删知识库——都收敛到它）在
`db.delete()` 之前调 `originals.delete()`：

- **不抛错**：存储短暂不可用不该让「删文档」失败，那会让用户卡在删不掉的状态里；
- **字段先清空**：避免留下指向已删对象的 key；
- 极端情况下留下的孤儿由运维按 `knowledge/<tenant>/` 前缀清理（与暂存区孤儿巡检分开）。

## 3. 边界

- **默认关**：关着时不上传原件、`has_original=false`，行为与从前逐字节一致；
- **不做版本历史**：只保留「当前这一版」原件，历史版本请走备份/快照；
- **不做在线预览渲染**：`?preview=1` 是把原件原样交给浏览器（PDF/图片可直接显示），
  不额外做 PDF→图片之类的转换；
- **不自动重解析**：换解析器后需要显式 `POST /documents/{id}/reindex`（现有接口），
  原件只是让这一步重新变得**可能**——`requeue_document()` 在暂存区那份已经不在时，
  会从保留的原件重新落一份暂存文件再排队（否则「重新索引」只能按旧文本重切，
  换了解析器也验证不了）。
- **不改变聊天附件的行为**：会话附件仍然「只存文本不存原件」（`api-contract.md` §聊天附件）。

## 4. 实现位置

| 位置 | 内容 |
|---|---|
| `backend/app/services/knowledge_base/originals.py` | `enabled` / `store` / `read` / `materialize` / `delete` |
| `backend/app/api/v1/knowledge/knowledge_upload.py` | 三条上传路径接线 |
| `backend/app/api/v1/knowledge/documents.py` | `/original` 优先读原件，回落暂存区 |
| `backend/app/services/knowledge_base/knowledge.py` | `delete_document()` 清理原件 |
| `backend/app/models/entities.py` | 四个列 + `has_original` 属性 |
| `backend/alembic/versions/a7f3c2d8e901_add_knowledge_originals.py` | 迁移 |
| `backend/tests/knowledge/test_knowledge_originals.py` | 9 条 |

## 5. 测试

`backend/tests/knowledge/test_knowledge_originals.py`：

1. 默认关：`has_original=false`、库里没有 key、存储后端没有对象；
2. 打开后：字段齐全、字节与 sha256 对得上；
3. 两个文档同内容 → 两条独立 key（删一份不影响另一份）；
4. 下载优先原件；老文档回落到暂存区；两者都没有 404；
5. 删文档 / 删库 → 原件清空；
6. 替换文档 → 旧 key 被删、只留一份。
