# prism-tools

独立 Python 工具目录和文件检查库。需要 Python 3.11 及以上，运行时只使用标准库。

从仓库根目录安装并查询

```sh
python -m pip install ./packages/prism-tools
prism-tools --kit python
prism-tools --describe file.compare
prism-tools "git status"
```

```python
from prism_tools import ToolRegistry

registry = ToolRegistry(allowed={"file.compare", "file.checksum"})
print(registry.search("file.compare"))
files = {"a": b"blue", "b": b"blur"}
print(registry.execute("file.compare", {"paths": ["a", "b"]}, read_bytes=files.__getitem__))
```

目录涵盖 589 个工具和 57 个工具包。list、describe、search 可独立使用。portable 为真时，execute 支持 file.compare、file.checksum、file.duplicates。调用方提供经过授权的字节读取函数，负责校验路径、访问权限和资源限制。默认不打开任何本地文件。其余操作由宿主执行，直接调用会抛出 NotImplementedError。

目录中的 arguments 为参数名提示。组合授权工具的完整定义由宿主注册，缺失的参数和只读标记返回 None。工具包归属仅用于发现，不代表授权。Prism 的权限裁决、审批、审计和产物管理继续由宿主负责。

开发时在本目录执行 `python -m pip install -e .` 和 `python -m unittest discover -s tests`。构建发行包使用 `python -m pip wheel --no-deps . -w dist`。
