# ONNX 嵌入后端（本地语义模型）

> 对标：Octop 知识库侧的本地嵌入接入（见 [octop-feature-inventory.md](../planning/octop-feature-inventory.md) §10）。
> 状态：**接入层与真实推理已实现**（默认关）；**模型目录管理已实现**；**受控模型下载目录已实现**（§3.6）；**独立 ONNX 推理接口已实现**（§3.6.1）。模型文件仍不入仓库，可由部署方自带或通过后台下载。
> 设计稿：[gap-closing-plan.md](../planning/gap-closing-plan.md) §2.4。

## 1. 问题

平台的默认嵌入实现是 `local-hash-v1`（`services/knowledge_base/embeddings.py`）：
中文按字符二元组、英文按词做特征，用 SHA-256 映射到固定 1024 维再 L2 归一化。

- 它是**词面**相似度：能把「预算 超支」和「预算 控制」拉到一起，
  但不懂同义改写（「超预算」和「花费超出计划」在它眼里是两段不相干的字）；
- 接真语义模型需要**下载模型或调云 API**，对自托管是额外依赖。

## 2. 根因

**不是「缺一个模型」，是「嵌入实现被写死成一个类」。**

上层（切块、检索、语义缓存、工具）只认 `EmbeddingProvider` 协议
（`name` / `dimension` / `embed`），但 `get_embedding_provider()` 里只有一条分支：
永远返回 `LocalHashEmbedding()`。要换实现，得改代码而不是改配置。

## 3. 方案

### 3.1 接口先定下来，实现可换

`EmbeddingProvider` 协议已经是多态的，缺的是**按配置选实现**这一步：

| 配置项 | 默认 | 说明 |
|---|---|---|
| `KNOWLEDGE_EMBEDDING_BACKEND` | `local-hash` | `local-hash` / `onnx`；写错的值直接报错（不静默回落） |
| `KNOWLEDGE_ONNX_MODEL_PATH` | 空 | `.onnx` 模型文件路径 |
| `KNOWLEDGE_ONNX_TOKENIZER_PATH` | 空 | HF `tokenizer.json` 路径 |
| `KNOWLEDGE_ONNX_MAX_BATCH` | `16` | 单次推理的批大小上限，超了自动切批 |
| `KNOWLEDGE_ONNX_TIMEOUT_SECONDS` | `10.0` | 每批推理的等待上限 |

**默认路径逐字节不变**：不 opt-in 就还是 `local-hash`，同样的稳定哈希、
同样的 L2 归一化、同样的 1024 维——`tests/models/test_onnx_embedding.py` 里用
三个 golden digest 把这件事钉死。

### 3.2 懒加载：默认路径不碰可选依赖

`onnx_embedding` 模块**只有**在 `KNOWLEDGE_EMBEDDING_BACKEND=onnx` 时才被 import。
默认路径既不 import `onnxruntime`，也不 import `tokenizers`——
测试里有一条用例专门断言这件事（子进程里 import 后检查 `sys.modules`）。

### 3.3 推理跑在哪（口径）

onnxruntime 的会话 **CPU 密集且不可重入**。处理方式：

- 会话只在一个**专属的单线程 executor**（`max_workers=1`）里被调用，
  「不可重入」由线程模型保证：同一个会话永远不会被两个线程同时碰；
- `embed()` 是**同步**方法（与 `EmbeddingProvider` 协议一致），
  调用它的那条线程会阻塞到推理结束；**等待有超时上限**，超时抛错而不是无限等；
- 批大小有上限，超过自动切批，每批各自计时；
- provider **按 (模型路径, tokenizer 路径, 批大小, 超时) 缓存**：
  每次调用都新建会话等于每次请求都重新加载一遍模型（几百毫秒到几秒）。

### 3.4 池化按 attention_mask

3 维输出 `[batch, seq, dim]` 按 `attention_mask` 做**均值池化**（padding 位不算数）；
2 维输出 `[batch, dim]` 说明模型内部已经池化好了，直接用。
两条路径最后都做 L2 归一化。

模型要的输入名认不出来就**报错**（`MODEL_NOT_CONFIGURED`，424）——
宁可失败，也不要塞一份错的输入让它算出一个看着正常、其实没意义的向量。

### 3.5 换实现必须重建索引

换嵌入实现会改变向量空间。老知识库必须**重建索引**。
检索时会比对 `knowledge_bases.embedding_model` 与当前 provider 的名字，
**不一致直接报错**（`embeddings.cosine` 维度不等抛 409），
不静默算出一个「检索全空」的结果。

provider 的名字是 `onnx:<模型标识>:<维度>`，带上维度是为了「同一个模型名、
换了份权重」这种情况也能被认出来——维度不同就不能混着检索。

### 3.6 模型目录与受控下载

**为什么只提供受控目录。** 任意 URL 下载会多开一个 SSRF 面，许可证也需要人工确认，所以平台
不接受自由 URL。但「不让部署方自己找文件」和「完全不管模型」都不合适：模型散在目录里时运维
看不见装了什么、切模型要重启、删模型只能 `rm -rf` 且可能删掉正在用的那份。因此平台提供
**经过挑选的模型目录**下载，以及目录扫描/删除接口。

模型下载走已有的 `ModelDownloadJob` 队列（`POST /api/v1/model-downloads`，`kind=onnx`），需要
`MODEL_DOWNLOAD_WORKER_ENABLED=true` 才会启动 worker。当前目录只有一个 MIT 许可的中文 BGE 小模型；
下载先写临时目录，逐文件校验大小与 SHA-256（目录项提供时），全部成功后整体换入模型目录。
正在使用的模型不会被覆盖。

目录约定（`KNOWLEDGE_ONNX_MODELS_DIR`，默认 `.local/onnx-models`）：

```text
<root>/
  bge-small-zh/
    model.onnx
    tokenizer.json
```

**一个子目录 = 一个模型，目录名就是模型名。** 两个文件缺一不可——只认固定文件名，
是为了让「这个目录能不能用」有一眼可判的答案。

| 配置项 | 默认 | 说明 |
|---|---|---|
| `KNOWLEDGE_ONNX_MODELS_DIR` | `.local/onnx-models` | 目录根 |
| `KNOWLEDGE_ONNX_MODEL_NAME` | 空 | 按目录名选模型；**配了它优先于显式路径** |

`KNOWLEDGE_ONNX_MODEL_PATH` / `KNOWLEDGE_ONNX_TOKENIZER_PATH` 继续有效（老部署零改动）。
名字优先是有意的：那是唯一让「界面选的模型」压过旧环境变量的方式。反过来，只配了
显式路径时，目录页也会反推出「现在用的是哪个模型」（路径落在目录里时）。

接口（平台超管，与 Ollama 目录同一权限面）：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/model-downloads/onnx/models` | 列出目录里的模型：大小、是否在用、`problems`（缺文件/空文件/名字不合法） |
| DELETE | `/api/v1/model-downloads/onnx/models?name=` | 删目录；**正在使用的模型 409** |
| GET | `/api/v1/model-downloads/onnx/catalog` | 列出可一键下载的模型、文件、许可与大小 |
| POST | `/api/v1/model-downloads` | 排队下载（`kind=onnx`）；进度/重试沿用模型下载任务接口 |

**坏目录不抛错**：扫描把问题列进 `problems`，页面上能看见「我明明放进去了」的原因；
只有真正被选中时才 424（`resolve_model()` 会把「名字对、目录在、两个文件都非空」
一次校验完，错误发生在取 provider 的那一刻，而不是第一次检索）。

实现：`backend/app/services/knowledge_base/onnx_catalog.py`。

### 3.6.1 独立 ONNX 推理接口

除知识库检索内部使用外，平台还提供独立的本地 ONNX 推理面：

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/onnx/status` | 读 | 返回可用模型、当前模型、运行时与每个模型的问题 |
| POST | `/api/v1/onnx/embeddings` | 平台管理员 | 指定模型名或使用当前模型，批量返回向量、维度与耗时 |

推理不依赖模型下载 worker：模型可以经由目录下载，也可以由部署方直接放进模型目录。没有可用模型时
返回 424；单次最多 32 条文本，单条文本最多 8000 字符。实现：
`backend/app/services/knowledge_base/onnx_service.py`。

### 3.7 三件必须同时具备的东西

1. **推理运行时 `onnxruntime`**：ONNX 嵌入与 OCR 安装清单引用同一份版本清单。
   只安装了核心依赖时，`backend/requirements/onnx.txt` 会补齐运行时；
2. **tokenizer `tokenizers`**（HF 的 Rust 实现，纯 wheel、无需编译）：
   **可选依赖**，清单在 `backend/requirements/onnx.txt`（`tokenizers==0.23.3`）；
   没装时 ONNX 后端不可用，但默认的 local-hash 路径**完全不受影响**；
3. **模型文件**（`.onnx` + `tokenizer.json`）：**不进仓库**。各模型许可证不同
   （部分有商用限制），必须由部署方逐个确认后自己放置。

## 4. 边界

- **默认关闭**：`KNOWLEDGE_EMBEDDING_BACKEND` 默认 `local-hash`；
- **模型文件不入库**：仓库里不放任何 `.onnx`；
- **换后端必须重建索引**：老向量与新向量不能混；
- **推理层另算**：`index_worker.py` 的 `replace_document_chunks(...)` 与
  `agent_harness.py` 的语义缓存读写是**异步函数里的同步调用**，
  ONNX 后端下会占住事件循环——属于「推理层」批次。

## 5. 明确不做

- **不做任意 URL 下载**：平台只接受 §3.6 的精选目录项；许可证由目录项逐条标明，部署方可审阅后
  再下载。模型文件仍不入仓库，运维也可以自行把文件放进 `KNOWLEDGE_ONNX_MODELS_DIR/<name>/`。
- **不做 GPU 加速**：onnxruntime 的 CPU provider 已够用，且 GPU 依赖会让
  部署环境变复杂；
- **不做向量库的向量压缩 / 量化**：换实现就已经要重建索引了，
  再叠一层量化会让「向量到底是谁算的」更难查；
- **不做多模型同时在线**：一次只有一个嵌入后端；
- **不把 tokenizers 放进主 requirements**：默认路径不需要它。

## 6. 测试

`backend/tests/models/test_onnx_embedding.py`（27 条 + 1 条 skip）：

- 默认路径：三个 golden digest 逐字节不变；默认 import 不拉可选依赖；
- 后端切换：按配置选中 onnx provider；未知后端名明确报错；
- provider 行为：3 维输出按 attention_mask 池化并归一化（padding 不算数）；
  2 维输出直接用；按模型声明的输入名组装 feed；不认识的输入报错；
  会话只在专属线程里被碰；超时抛错而不是返回半截向量；
  批大小上限生效；provider 按 key 缓存。
- 真实推理相关用例用 `skipif` 跳过（需要 ≥90MB 的 `.onnx` 文件，仓库不塞大文件）。

`backend/tests/models/test_onnx_catalog.py`（24 条）覆盖模型目录：

- 扫描：按名字排序、报告大小、坏目录进 `problems` 而不是抛错、根目录不存在返回空、
  标记当前选中的模型；
- 解析：两个路径都返回；未知/不完整模型 424；`../escape`、`a/b`、`.hidden` 等非法名 422；
- 当前选中：来自配置名、从显式路径反推、目录外的路径不算；
- 删除：删目录并返回释放字节数、**正在使用 409**、不存在 404、路径穿越 422；
- 接线：`get_embedding_provider()` 配了名字时用目录解析的路径，没配时回落显式路径。

`backend/tests/models/test_onnx_catalog_api.py`（6 条）覆盖接口：非平台超管 403、
列表里 `usable` / `problems` 如实返回、删除成功、删当前模型 409、未知 404、非法名 422。

`backend/tests/models/test_model_download_jobs.py` 增加 ONNX 目录/排队/worker 分支用例：
目录只列精选模型并带许可与文件、`kind=onnx` 可排队、worker 调用 ONNX 下载器而不是 Ollama。
