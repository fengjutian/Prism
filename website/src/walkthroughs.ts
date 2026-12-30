import type { guides } from './guides';

type Topic = typeof guides[number]['slug'];
type Pair = readonly [string, string];
interface Walkthrough {
  nodes: readonly [Pair, Pair, Pair];
  decision: Pair;
  pass: Pair;
  fail: Pair;
  test: Pair;
  diagnose: Pair;
}

export const walkthroughs = {
  agents: {
    nodes: [['提示词草稿', 'Draft prompt'], ['会话预览', 'Preview run'], ['发布快照', 'Release snapshot']],
    decision: ['A17 覆盖当前情况吗？', 'Does A17 cover this case?'],
    pass: ['引用规则并给出结论', 'Cite A17 and answer'],
    fail: ['说明需人工核实', 'Refer to a human'],
    test: ['固定签收时间为三天前，只改变包装状态。未拆封时应说明可以申请退货。已拆封时，直接拒绝退货也算失败，因为 A17 没有规定这种情况。', 'Keep delivery at three days ago and vary only the seal. An unopened item qualifies for a return request. A flat refusal for an opened item also fails the test because A17 leaves that case open.'],
    diagnose: ['如果两次都同意退货，检查提示词是否漏掉“未拆封”。如果预览正确而发布后出错，先比对快照中的规则，再核对本次请求命中的版本。', 'If both qualify, check the prompt for the word “unopened”. If only the live answer fails, compare the saved rule with the draft and check which version served the request.'],
  },
  knowledge: {
    nodes: [['原文切块', 'Passages'], ['检索排名', 'Ranked hits'], ['答案引用', 'Citations']],
    decision: ['候选片段里有完整的 B24 吗？', 'Is the complete B24 rule in the results?'],
    pass: ['核对答案与原文', 'Compare answer with source'],
    fail: ['检查切块和检索范围', 'Inspect chunks and scope'],
    test: ['记录两次查询中 B24 的位置，打开片段并圈出“订单号”和“照片”。即使答案写对了两项，引用指向 A17 也应记为失败。', 'Record the rank of B24 for each query. Open the passage and locate both “order ID” and “photo”. An answer listing both still fails if it cites A17.'],
    diagnose: ['若编号与材料分在两个片段，把规则改成独立段落，重新保存并等待索引更新。复测时保持问题和用户不变，比较新旧片段。', 'If the ID and evidence fall in separate chunks, give the rule its own paragraph. Save and wait for indexing. Compare passages using the same account and question.'],
  },
  teams: {
    nodes: [['协调者分工', 'Supervisor'], ['撰写与复核', 'Draft & review'], ['汇总答复', 'Final reply']],
    decision: ['审核员拿到了草稿和 B24 原文吗？', 'Did the reviewer get the draft and B24?'],
    pass: ['逐项对照材料', 'Check each requirement'],
    fail: ['补齐派发上下文', 'Supply missing context'],
    test: ['让撰写员在测试草稿里故意漏掉照片。预期审核员明确指出遗漏，协调者在最终答复中补齐。保留草稿、审核意见和终稿，逐份比较。', 'Ask the writer to omit the photo deliberately. Expect the reviewer to flag it and the supervisor to restore it. Compare the draft, review and final reply side by side.'],
    diagnose: ['如果审核意见正确但终稿仍漏项，检查协调者是否收到审核结果。若审核员只复述规则，查看第二次派发的输入中是否包含实际草稿。', 'If the final reply ignores a valid correction, check that the supervisor received the review. If the reviewer merely repeats the rule, inspect the second call for the actual draft.'],
  },
  workflows: {
    nodes: [['工具策略', 'Tool policy'], ['审批待办', 'Approval'], ['恢复运行', 'Resume run']],
    decision: ['所有必需步骤都批准了吗？', 'Have all required steps passed?'],
    pass: ['执行工具并回传结果', 'Run tool and return result'],
    fail: ['等待或终止，暂不执行', 'Wait or stop without sending'],
    test: ['给模拟发送工具加一个计数器。第一级批准后应为 0，最后一级批准且调用成功后应为 1。换一个测试编号，在第二级拒绝，新编号的计数应保持 0。', 'Count mock sends by test ID. Expect zero after the first approval and one after a successful final call. With a fresh ID, reject at the second stage and verify zero sends.'],
    diagnose: ['收到 202 后先核对原运行的审批记录。若已有最终批准但计数仍为 0，查看工具调用结果和错误，再决定是否重试，避免重复发送。', 'After a 202, inspect the original approval record. If approval is complete but the count is zero, check the tool result and errors before retrying to avoid duplicate sends.'],
  },
  extensions: {
    nodes: [['MCP 服务', 'MCP server'], ['工具注册表', 'Tool registry'], ['助手调用', 'Agent call']],
    decision: ['助手获准使用同步后的工具名吗？', 'Is the synced tool name allowed?'],
    pass: ['用模拟订单查询', 'Query a mock order'],
    fail: ['核对名称与授权范围', 'Check name and permissions'],
    test: ['准备一个已知状态的模拟订单和一个不存在的编号。第一次应返回预设状态，第二次应如实说明查无记录。对照工具原始返回，排除沿用上次结果的情况。', 'Prepare one mock order with a known status and one missing ID. Expect the saved status, then a clear no-match answer. Compare raw results to catch reuse of the first status.'],
    diagnose: ['按顺序对照预览中的参数定义、注册表中的工具名、实际调用的参数值。若工具收到空编号，先修正参数映射，再测试服务连接。', 'Compare the preview schema, registered name and actual arguments in order. If the tool received an empty ID, correct the argument mapping before testing connectivity again.'],
  },
  backup: {
    nodes: [['源租户清单', 'Inventory'], ['JSON 导出', 'JSON export'], ['隔离导入', 'Test import']],
    decision: ['目标会话仍关联正确的助手吗？', 'Does the restored chat link to the right agent?'],
    pass: ['复测知识引用', 'Retest citations'],
    fail: ['检查跳过项与新 ID', 'Inspect skips and new IDs'],
    test: ['导出前选一个助手、一条会话和一个可命中的问题，记下名称、会话片段和预期引用。导入后用目标凭据逐项查找，再开新会话复测同一问题。', 'Before exporting, record an agent name, a chat excerpt and the expected citation for a test question. Locate each with destination credentials and repeat the question in a new chat.'],
    diagnose: ['若创建数量符合预期但检索为空，先确认目标库存在原文，再检查索引状态和助手关联。保留首次导入报告，避免反复合并让差异难以追踪。', 'If counts match but retrieval is empty, verify the source text, index status and library assignment in the destination. Keep the first import report so repeated merges do not obscure differences.'],
  },
} as const satisfies Record<Topic, Walkthrough>;
