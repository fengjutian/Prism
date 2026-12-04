# ONNX 嵌入后端（本地语义模型）

> 对标：Octop 知识库侧的本地嵌入接入（见 [octop-feature-inventory.md](../planning/octop-feature-inventory.md) §10）。
> 状态：**接入层已实现**（默认关；真实推理需部署方自带模型文件）。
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

### 3.6 三件必须同时具备的东西

1. **推理运行时 `onnxruntime`**：已经在 `backend/requirements.txt` 里
   （rapidocr 的依赖），**不需要新增**；
2. **tokenizer `tokenizers`**（HF 的 Rust 实现，纯 wheel、无需编译）：
   **可选依赖**，清单在 `backend/requirements-onnx.txt`（`tokenizers==0.23.3`）；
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

- **不做导入期下载模型**：模型从哪来、许可证怎么确认，是部署方的事；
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
