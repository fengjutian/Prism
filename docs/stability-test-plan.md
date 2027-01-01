# 稳定性测试方案

<!-- acceptance: test-quality-next-batch status: planned -->
验收状态：**属性测试与变异测试**（[验收证据](acceptance/evidence/test-quality-next-batch.md)）

## 1. 这条轴解决什么

稳定性 = 系统在**异常、并发、崩溃**下仍然给出**确定结果**。

它和 `docs/test-quality-improvement-plan.md` 讲的是两条不同的轴：

- 测试质量关心「覆盖到没有、断言有没有效」——用例本身够不够硬。
- 稳定性关心「出事了会怎样」——故障注入、并发争用、进程被强杀之后，
  系统是给出确定结果，还是静默损坏、卡死、或把别人的进度覆盖掉。

只做前者，线上照样会因为「两条路径同时碰到同一份数据」而出事。

## 2. 当前基线（2026-12-24 落地）

| 组 | 位置 | 断言的东西 | CI |
| --- | --- | --- | --- |
| 超时护栏 | `backend/pyproject.toml` | 单条用例超时即失败并打印线程栈，不再空转到 job 超时 | 随 backend job |
| 崩溃一致性 | `backend/tests/platform/test_crash_consistency.py` | 未提交的事务不留半条事件；已提交的事件一条不少；活着的 worker 不被判死；被杀死的 worker 留下的断点仍可被接管 | `stability` job |
| 业务并发 | `backend/tests/execution/test_business_concurrency.py` | 断点只能被领取一次；同一会话并发跑两次流不串消息、不撞序号；同一副作用并发请求只生效一次 | `stability` job |

支撑件（不算用例，但被两组共用）：

- `backend/tests/fixtures/crash_child.py`：扮演被强杀的 worker 的子进程入口。
- `backend/tests/fixtures/crash_process.py`：父进程侧起子进程、等就绪、强杀、等 PID 真正消失。
- `backend/tests/fixtures/checkpoint_run.py`：造一个「带着可接管断点」的运行（断点结构由产品代码自己写出来）。
- `backend/tests/fixtures/streaming.py`：SSE 事件解析。

## 3. 落地时发现并修掉的一个真 bug

`backend/app/services/agents/recovery/task_recovery.py` 的 `dead_worker()`：

Windows 分支原来只看 `OpenProcess` 成功与否。被强杀的进程只要句柄还没释放
（比如它的父进程先死了），PID 就能继续被打开，而打开的是一个**早就退出的进程**——
于是永远判成「还活着」。

后果是：崩溃恢复在 Windows 上等于没有。断点里的 owner 永远被认为还活着，
`recoverable()` 永远返回 False，这次运行永远卡在「运行中」，没人能接管它。
桌面端是本项目的主路径（见 `docs/roadmap.md`），这条路径等于是哑的。

改成查退出码：`STILL_ACTIVE(259)` 才算活着，别的退出码说明它已经结束。
Linux 分支原本就是对的（`os.kill(pid, 0)` 抛 `ProcessLookupError`），
这次只是让 Windows 与 Linux 对齐。

回归用例在 `backend/tests/platform/test_crash_consistency.py`：
活着时判 False、杀掉后判 True，两个方向都锁住。

## 4. 怎么跑

本地（与 CI 同一批检查）：

```
python scripts/check_all.py
```

其中「稳定性专项（崩溃一致性 + 业务并发）」是一道独立门禁，失败时能一眼看出
是稳定性问题，而不是「某个用例挂了」。单独跑：

```
cd backend && python -m pytest tests/platform/test_crash_consistency.py tests/execution/test_business_concurrency.py
```

CI：`.github/workflows/reliability.yml` 的 `stability` job。
主干的 backend job 也会跑这些用例（它们就在 `backend/tests/` 下），
`stability` job 是把结果单独摘出来、并留成 artifact。

## 5. 写这类用例的硬规矩

并发与崩溃用例本身就是新的不稳定源，所以有四条硬规矩：

1. **用 barrier 同步起跑**，不要用 `sleep` 猜时序——猜出来的时序在不同机器上
   必然不一样，那测出来的是运气不是行为。
2. **每个线程独立开数据库会话**。共享 Session 的写入会互相看不见，
   测到的是假象。
3. **强杀用真信号**：POSIX 用 `SIGKILL`，Windows 用 `taskkill /F /T`。
   「优雅退出」会把该提交的都提交、该回滚的都回滚，问题恰恰出在两者之间。
4. **断言「确定结果」，不是「没报错」**。「一个成功、一个被拒」要断言清楚
   拒绝码是 409 而不是 500——两者的用户含义完全不同。

## 6. 还没做的（下一批）

按投入产出排序，仍然是 `docs/test-quality-improvement-plan.md` 里那三阶段的
后半程：

- **属性测试**（Hypothesis）：工具参数 schema、路径规范化、租户键、序列化、
  签名校验这些「输入形状不可枚举」的地方，只能靠属性测试补。
- **变异测试**：验证「测试本身有效」——85% 行覆盖率与全绿，都不能证明断言在生效。
- **flake 归因**：每日同批跑 3 次统计 flake 率。注意 `pytest-rerunfailures`
  只能出现在统计 job，不能用来让 PR 变绿。
- **长稳与资源泄漏**：现在的 `test_endurance` 只是一批文件，不是耐久。
- **版本矩阵**：Python 3.11/3.13、SQLite 新版、依赖升降级各一格。
