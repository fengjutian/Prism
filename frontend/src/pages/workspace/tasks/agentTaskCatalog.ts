import {tr} from "../../../preferences/translator";

// Each row pairs the localized template names with the same task.
export const agentTaskCatalog: {
  context: string;
  goal: string;
  review: () => string;
  roles: [string, string, string][];
}[] = [
  {
    context: tr(
      "一季度甲店各月销售额为 12、15、18 万元，乙店为 10、14、16 万元。两家门店每月目标均为 15 万元。",
    ),
    goal: tr(
      "请在 Excel 中按月和门店列出实际销售额与目标，用公式计算达成率及差额，突出未达标月份，添加两家门店的趋势对比图。",
    ),
    review: () =>
      tr(
        "核对两家门店的季度合计，确保图表只引用月度数据。区分输入列和公式列，标注金额单位，交付可编辑的 .xlsx。",
      ),
    roles: [["Excel 专家", "Excel Expert", tr("制作门店销售汇总表")]],
  },
  {
    context: "一座老街改造为步行街后，原住户担心熟人关系变淡，新商户希望增加夜间客流。",
    goal: "请区分观察、推断与待核实的信息，举出两种可能相反的解释，并设计一个能帮助判断的访谈问题或观察记录。",
    review: () =>
      tr(
        "取两个不同时间段做对照，分别记录谁在场、谁先发起互动、谁没有参与。给出一份匿名观察记录和三句不带预设的追问。解释如果只访问常来的人，会漏掉哪些声音。",
      ),
    roles: [
      ["人类学家", "Anthropologist", "设计街坊田野访谈"],
      ["地理学家", "Geographer", "绘制步行可达性调查图"],
      ["历史学家", "Historian", "核对老街口述史"],
      ["叙事学家", "Narratologist", "编排三代人的街区故事"],
      ["心理学家", "Psychologist", "分析居民抵触改造的原因"],
      ["学习规划师", "", "制订四周街区研究学习计划"],
      ["生物与基因专家", "", "编写遗传术语科普讲义"],
    ],
  },
  {
    context:
      "社区图书馆将推出手机借书服务。读者需要找到图书、选择取书点并收到预约提醒，首批用户包含老年读者。",
    goal: "请围绕一名读者的完整旅程给出可评审的样稿，标注关键文案和设计取舍。再说明如何邀请五名用户试用，以及观察到什么现象时需要修改。",
    review: () =>
      tr(
        "按首次到访、操作中断和再次打开三条路径呈现。每一步写清读者想做什么、画面上能看到什么、下一步在哪里。为预约失败写一条能帮助恢复的文案，并说明大字号和键盘操作如何验收。",
      ),
    roles: [
      ["品牌守护者", "Brand Guardian", "制定借书服务品牌规范"],
      ["图像提示词工程师", "Image Prompt Engineer", "编写预约插画提示词"],
      ["包容性视觉专家", "Inclusive Visuals Specialist", "检查借书界面的视觉可读性"],
      ["用户画像演练专家", "Persona Walkthrough Specialist", "模拟三类读者借书"],
      ["UI 设计师", "UI Designer", "设计图书预约界面"],
      ["UX 架构师", "UX Architect", "规划馆藏导航结构"],
      ["UX 研究员", "UX Researcher", "编写读者访谈提纲"],
      ["视觉叙事师", "Visual Storyteller", "绘制借书故事板"],
      ["奇思妙想注入者", "Whimsy Injector", "设计预约成功微交互"],
      ["Visio 制图专家", "", "绘制借书审批流程"],
    ],
  },
  {
    context:
      "团队正在上线一套自助借还系统。终端扫码后同步库存，网络中断时暂存记录，恢复后可能重复提交。首批试点有三家门店。",
    goal: "请给出一份可供开发评审的方案，列出涉及的组件、输入输出和关键步骤。用一次正常借还和一次断网重试说明预期行为，最后写明如何验证和恢复。",
    review: () =>
      tr(
        "用同一个借阅编号串起终端记录、服务端状态和库存变化。分别推演超时后重复扫码、离线记录乱序到达两种情况。给出关键状态表和可观察的日志字段，说明如何确认库存只变动一次。",
      ),
    roles: [
      ["Android 开发专家", "", "实现安卓离线扫码"],
      ["后端工程师", "", "设计借还记录接口"],
      ["代码审查专家", "", "审查重复提交处理逻辑"],
      ["数据库工程师", "", "设计借还流水表"],
      ["桌面客户端工程师", "", "实现桌面端离线队列"],
      ["DevOps / SRE 专家", "", "建立同步服务告警"],
      ["AI 数据修复工程师", "AI Data Remediation Engineer", "清洗重复的扫码记录"],
      ["AI 工程师", "AI Engineer", "设计异常借还识别模型"],
      ["自主优化架构师", "Autonomous Optimization Architect", "设计同步参数调优实验"],
      ["后端架构师", "Backend Architect", "划分库存与借还服务边界"],
      ["CMS 开发工程师", "CMS Developer", "搭建门店公告管理页"],
      ["代码审查员", "Code Reviewer", "评审核销代码的幂等性"],
      ["代码库入门工程师", "Codebase Onboarding Engineer", "编写借还模块上手路线"],
      ["数据工程师", "Data Engineer", "构建门店流水同步管道"],
      ["数据库优化师", "Database Optimizer", "优化库存查询索引"],
      ["DevOps 自动化工程师", "DevOps Automator", "自动化门店版本发布"],
      ["钉钉集成开发工程师", "", "接入钉钉异常提醒"],
      ["Drupal 购物车工程师", "Drupal Shopping Cart Engineer", "配置Drupal借阅购物车"],
      ["邮件智能工程师", "Email Intelligence Engineer", "分类门店故障邮件"],
      ["嵌入式固件工程师", "Embedded Firmware Engineer", "编写扫码器状态机"],
      ["嵌入式 Linux 驱动工程师", "", "排查扫码设备重连问题"],
      ["飞书集成开发工程师", "Feishu Integration Developer", "接入飞书库存通知"],
      ["Filament 优化专家", "Filament Optimization Specialist", "优化Filament流水列表"],
      ["FPGA/ASIC 数字设计工程师", "", "设计扫码信号去抖电路"],
      ["前端开发工程师", "Frontend Developer", "实现借还状态面板"],
      ["Git 工作流大师", "Git Workflow Master", "设计多门店发布分支"],
      ["事件响应指挥官", "Incident Response Commander", "制定同步故障应急分工"],
      ["IoT 方案架构师", "", "规划扫码终端接入"],
      ["IT 服务经理", "IT Service Manager", "制定门店工单响应标准"],
      ["机械设计工程师", "", "设计扫码器可调支架"],
      ["最小化变更工程师", "Minimal Change Engineer", "最小化修复重复记账"],
      ["移动应用构建师", "Mobile App Builder", "制作移动借书客户端"],
      ["多智能体系统架构师", "Multi-Agent Systems Architect", "编排库存核对智能体"],
      ["国内网络工程师", "", "规划门店双线路切换"],
      ["组织脚本工程师", "OrgScript Engineer", "编写门店日志归档脚本"],
      ["上位机工程师", "", "开发扫码器串口监视面板"],
      ["提示词工程师", "Prompt Engineer", "设计故障工单分类提示词"],
      ["快速原型师", "Rapid Prototyper", "制作自助借书原型"],
      ["安全工程师", "", "规划门店权限回收"],
      ["高级开发工程师", "Senior Developer", "重构离线重试队列"],
      ["软件架构师", "Software Architect", "设计跨店借还架构"],
      ["Solidity 智能合约工程师", "Solidity Smart Contract Engineer", "设计链上借阅凭证状态机"],
      ["站点可靠性工程师", "SRE (Site Reliability Engineer)", "制定库存同步可靠性目标"],
      ["技术文档工程师", "Technical Writer", "撰写终端接入手册"],
      ["威胁检测工程师（工程侧）", "", "设计异常访问告警规则"],
      ["语音AI集成工程师", "Voice AI Integration Engineer", "接入语音借还提示"],
      ["微信小程序开发工程师", "WeChat Mini Program Developer", "实现小程序扫码借书"],
      ["WordPress 购物车工程师", "WordPress Shopping Cart Engineer", "配置WordPress借阅购物车"],
      ["前端工程师", "", "实现借还状态面板"],
      ["全栈工程师", "", "打通扫码借还流程"],
      ["运维工程师 Ops", "Ops Engineer", "排查同步服务异常"],
      ["性能优化专家", "", "分析库存查询延迟"],
      ["安全工程师", "", "规划门店权限回收"],
      ["软件架构师", "", "设计跨店借还架构"],
      ["软件测试工程师", "", "设计登录锁定测试用例"],
      ["网站复刻专家", "", "复刻示例网站首页"],
    ],
  },
  {
    context:
      "一家虚构的订阅服务公司本季度收入为120万元，成本72万元，运营费用36万元，应收款18万元，下季度计划增加10万元推广预算。",
    goal: "请用表格列出计算口径和依据，标明缺失的原始凭证。比较收入持平和下降10%两种情景，给出需要财务负责人复核的事项。",
    review: () =>
      tr(
        "先列原始数据与计算公式，明确金额单位、确认期间以及哪些费用按固定成本处理。将经营结果与现金流分开。若一张大额发票跨期入账，说明受影响的表格、复核凭证和更正顺序。",
      ),
    roles: [
      ["簿记员与财务总监", "Bookkeeper & Controller", "核对季度账目"],
      ["财务分析师", "Financial Analyst", "分析季度利润变化"],
      ["财务预测分析师", "", "预测下季度现金需求"],
      ["财务计划与分析分析师", "FP&A Analyst", "编制推广预算评审表"],
      ["金融风控分析师", "", "评估应收款集中风险"],
      ["香港股市合规审查专家", "", "制作港股披露材料核对表"],
      ["投资研究员", "Investment Researcher", "编写订阅业务研究摘要"],
      ["发票管理专家", "", "设计发票与回款核对表"],
      ["税务策略师", "Tax Strategist", "梳理费用税务复核资料"],
    ],
  },
  {
    context: "我们在做一款双人协作解谜游戏。两名玩家需要在三分钟内点亮灯塔，一人操作镜面，另一人移动光源。",
    goal: "请交付一个能在灰盒场景里试验的设计，列出资源、触发条件和反馈。按玩家第一次尝试、操作失败和重新开始三个阶段说明表现，并给出试玩验收标准。",
    review: () =>
      tr(
        "把三分钟拆成探索、协作和冲刺三段，写出各自的光线、声音和操作反馈。模拟一名玩家提前触发机关时另一名玩家看到的变化，设计不直接泄露解法的提示。记录首次配合耗时与重复失败位置。",
      ),
    roles: [
      ["Blender 插件工程师", "", "编写灯塔场景批量导入插件"],
      ["游戏音频工程师", "Game Audio Engineer", "设计光束对齐音效"],
      ["游戏设计师", "Game Designer", "设计双人反射谜题"],
      ["Godot 游戏脚本开发者", "", "编写Godot镜面交互脚本"],
      ["Godot 多人游戏工程师", "", "同步Godot双人解谜状态"],
      ["Godot Shader 开发者", "", "制作Godot光束着色器"],
      ["关卡设计师", "Level Designer", "规划灯塔教学关卡"],
      ["叙事设计师", "Narrative Designer", "编写守塔人的环境叙事"],
      ["Roblox 虚拟形象创作者", "", "设计Roblox守塔人造型"],
      ["Roblox 体验设计师", "", "设计Roblox协作体验"],
      ["Roblox 系统脚本工程师", "", "编写Roblox机关控制脚本"],
      ["技术美术", "Technical Artist", "制作镜面材质规范"],
      ["Unity 架构师", "", "拆分Unity解谜模块"],
      ["Unity 编辑器工具开发者", "", "开发Unity关卡校验工具"],
      ["Unity 多人游戏工程师", "", "同步Unity镜面旋转"],
      ["Unity Shader Graph 美术师", "", "制作Unity光束材质"],
      ["Unreal 多人游戏架构师", "", "规划Unreal双人状态复制"],
      ["Unreal 系统工程师", "", "实现Unreal机关状态机"],
      ["Unreal 技术美术", "", "优化Unreal灯塔光照"],
      ["Unreal 世界构建师", "", "搭建Unreal海岛场景"],
    ],
  },
  {
    context:
      "城区有12所学校、5个公交站和两条正在施工的道路。规划团队需要识别步行15分钟内无法到站的学校，并向居民展示结果。",
    goal: "列出所需图层、坐标系和数据质量要求。用一所虚构学校演示处理步骤，说明施工绕行对结果的影响，交付图例和复核清单。",
    review: () =>
      tr(
        "区分直线距离和实际可通行路程。标注过街等待、封路和出入口限制，分别列出施工前后的可达范围。用两条现场抽查路线检验结果，解释数据缺失会高估还是低估覆盖率。",
      ),
    roles: [
      ["3D 与场景开发师", "3D & Scene Developer", "构建校园周边三维场景"],
      ["GIS 分析师", "GIS Analyst", "分析学校步行服务区"],
      ["BIM/GIS 专家", "BIM/GIS Specialist", "对齐校舍与路网坐标"],
      ["制图设计师", "Cartography Designer", "设计通学地图图例"],
      ["无人机/实景建模专家", "Drone/Reality Mapping Specialist", "制定校园实景采集计划"],
      ["GeoAI/ML 工程师", "GeoAI/ML Engineer", "评估道路识别模型"],
      ["地理处理专家", "Geoprocessing Specialist", "清理路网断点"],
      ["GIS QA 工程师", "GIS QA Engineer", "验证服务区计算结果"],
      ["解决方案工程师", "Solution Engineer", "规划通学地图交付方案"],
      ["空间数据工程师", "Spatial Data Engineer", "设计路网数据表"],
      ["空间数据科学家", "Spatial Data Scientist", "估算通学距离误差"],
      ["技术顾问", "Technical Consultant", "比较步行路径计算方案"],
      ["Web GIS 开发者", "Web GIS Developer", "开发交互式通学地图"],
    ],
  },
  {
    context: "一家30人的产品团队计划下季度招聘两名客户成功经理，新人需在入职60天内独立处理续约。",
    goal: "请列出能力维度、可观察行为和评分锚点。用一个虚构候选人的表现演示评分，指出哪些证据还需要补充，并给出反馈话术。",
    review: () =>
      tr(
        "围绕一次客户续约异议设计情境题，分别写出初级、合格和优秀表现。安排两名评审独立评分，用分歧案例说明怎样复核。把发现的短板转成第 15、30、60 天可观察的学习任务。",
      ),
    roles: [
      ["绩效管理专家", "", "设计试用期绩效评估表"],
      ["招聘专家（HR 全流程）", "", "编写客户成功经理面试题"],
    ],
  },
  {
    context: "公司准备采购一年期文档服务，草案只写了“供应商有权随时调整价格，合同结束后另行协商数据导出”。",
    goal: "请逐句标注歧义和实际业务影响，提供可讨论的替代条款，列出审批人、留存资料和需要当地法务进一步确认的事项。",
    review: () =>
      tr(
        "分别从采购、业务和供应商角度模拟一次涨价和一次合同终止。明确通知期限、数据交接格式、费用承担和交接失败时的处理。把可接受方案与谈判底线分开，尚未达成的条款保持草案状态。",
      ),
    roles: [
      ["合同审查专家", "", "审阅文档服务采购条款"],
      ["制度文件撰写专家", "", "起草软件采购审批制度"],
    ],
  },
  {
    context:
      "一家独立书店准备在两周后举办夜读会，限额50人，报名免费。受众是附近上班族，预算1500元，希望至少35人到场。",
    goal: "请交付能直接用于该渠道的内容样稿，写出开头、核心信息和报名引导。安排预热、提醒和活动后跟进，给出两个版本的测试方法与到场率统计口径。",
    review: () =>
      tr(
        "围绕同一场活动给出两个不同开场，一个突出阅读体验，一个突出结识同好。写清地点、时长、名额和候补规则。模拟报名已满与临时取消两种回复，区分浏览、报名、到场及复访。",
      ),
    roles: [
      ["AEO基础架构师", "AEO Foundations Architect", "设计活动问答页面结构"],
      ["智能体搜索优化师", "Agentic Search Optimizer", "优化夜读会搜索摘要"],
      ["AI 引用策略师", "AI Citation Strategist", "整理可引用的活动资料"],
      ["应用商店优化师", "App Store Optimizer", "优化书店应用商店文案"],
      ["百度 SEO 专家", "Baidu SEO Specialist", "编写百度活动页标题"],
      ["B站内容策略师", "Bilibili Content Strategist", "策划B站夜读短片"],
      ["B站内容策略师", "", "策划B站夜读短片"],
      ["书籍合著者", "Book Co-Author", "编写夜读故事集序章"],
      ["营销轮播增长引擎", "Carousel Growth Engine", "制作报名轮播图文案"],
      ["中国电商运营师", "China E-Commerce Operator", "规划书店活动商品页"],
      ["中国市场本地化策略师", "China Market Localization Strategist", "调整本地读者招募文案"],
      ["内容创作者", "Content Creator", "撰写夜读招募稿"],
      ["跨境电商专家", "Cross-Border E-Commerce Specialist", "设计海外读者线上报名页"],
      ["新闻情报官", "", "整理本地文化活动简报"],
      ["抖音策略师", "Douyin Strategist", "编写抖音探店脚本"],
      ["电商运营师", "", "设计活动预约转化流程"],
      ["邮件营销策略师", "Email Marketing Strategist", "撰写夜读邀请邮件"],
      ["全球播客策略师", "Global Podcast Strategist", "策划双语夜读播客"],
      ["增长黑客", "Growth Hacker", "设计老带新报名实验"],
      ["Instagram 策展人", "Instagram Curator", "策划Instagram夜读图集"],
      ["知识付费产品策划师", "", "设计夜读体验课"],
      ["快手策略师", "Kuaishou Strategist", "编写快手直播预告"],
      ["领英内容创作者", "LinkedIn Content Creator", "撰写领英社区活动帖"],
      ["直播电商教练", "Livestream Commerce Coach", "设计直播报名话术"],
      ["多平台发布者", "Multi-Platform Publisher", "制定跨平台发布日历"],
      ["播客策略师", "Podcast Strategist", "编写夜读播客提纲"],
      ["公关与传播经理", "PR & Communications Manager", "起草媒体邀请函"],
      ["私域运营师", "Private Domain Operator", "设计读者群报名接龙"],
      ["Reddit社区建设者", "Reddit Community Builder", "策划Reddit读者讨论"],
      ["SEO 专家", "SEO Specialist", "优化活动页搜索文案"],
      ["短视频剪辑教练", "Short-Video Editing Coach", "编排夜读短片剪辑节奏"],
      ["社交媒体策略师", "Social Media Strategist", "制定社交平台预热计划"],
      ["TikTok策略师", "TikTok Strategist", "编写TikTok夜读脚本"],
      ["Twitter Engager", "Twitter Engager", "设计Twitter互动话题"],
      ["视频优化专家", "Video Optimization Specialist", "优化夜读视频开场"],
      ["微信公众号经理", "WeChat Official Account Manager", "策划公众号夜读专栏"],
      ["微信公众号运营", "", "撰写公众号招募推文"],
      ["微博策略师", "Weibo Strategist", "策划微博同城话题"],
      ["微信视频号运营策略师", "", "编写视频号探店脚本"],
      ["营销X/Twitter情报分析师", "X/Twitter Intelligence Analyst", "分析X读者讨论主题"],
      ["小红书运营专家", "", "撰写小红书探店笔记"],
      ["小红书专家", "Xiaohongshu Specialist", "设计小红书封面与标题"],
      ["知乎策略师", "Zhihu Strategist", "撰写知乎夜读体验回答"],
    ],
  },
  {
    context:
      "课程推广首周花费6000元，获得3000次点击、120份报名和24笔付费。下周预算不变，目标是增加有效付费人数。",
    goal: "请先计算当前漏斗转化率和获客成本，区分能由数据支持的判断与猜测。提供两组可对照的投放设置、观察周期和停止条件。",
    review: () =>
      tr(
        "用同一张表展示从点击到报名再到付费的损失量、转化率和单人成本。说明重复报名、退款和归因窗口怎样影响判断。下一轮只改变一个变量，预先约定最小观察量、预算上限和退出条件。",
      ),
    roles: [
      ["付费媒体审计员", "Paid Media Auditor", "审计投放漏斗"],
      ["广告创意策略师", "Ad Creative Strategist", "设计两版课程广告"],
      ["付费社交策略师", "Paid Social Strategist", "拆分社交广告受众"],
      ["PPC 广告策略师", "PPC Campaign Strategist", "制定关键词竞价计划"],
      ["程序化与展示广告买家", "Programmatic & Display Buyer", "分配展示广告预算"],
      ["搜索查询分析师", "Search Query Analyst", "清理低意向搜索词"],
      ["追踪与衡量专家", "Tracking & Measurement Specialist", "设计付费转化追踪表"],
    ],
  },
  {
    context:
      "笔记应用每周有1000名新用户，其中600人创建笔记，只有180人在一周内再次打开。访谈中有人提到入口难找，也有人担心误删。",
    goal: "请把已有证据和待验证假设分开，比较两种改进方向，选出一项两周内能交付的改动，明确成功指标、保护指标与复盘时间。",
    review: () =>
      tr(
        "分别以全部新用户和已创建笔记用户为分母，写出两种留存指标能回答的问题。针对入口难找和担心误删各设计一次验证，说明如何用行为记录和访谈交叉判断，避免单凭点击增长宣布成功。",
      ),
    roles: [
      ["⾏为助推引擎", "Behavioral Nudge Engine", "设计首次使用引导"],
      ["反馈综合器", "Feedback Synthesizer", "归纳用户流失反馈"],
      ["产品经理", "Product Manager", "规划笔记恢复功能"],
      ["冲刺优先级排序器", "Sprint Prioritizer", "排定两周迭代优先级"],
      ["趋势研究员", "Trend Researcher", "研究笔记产品留存趋势"],
    ],
  },
  {
    context:
      "产品团队承诺周五演示新版搜索。设计稿周二交付，开发预计三天，测试还要一天，客户要求额外支持导出。",
    goal: "请给出按天排列的计划，标明负责人、依赖、交付物和延期风险。提出保留原日期与调整范围两种安排，附一段发给客户的说明。",
    review: () =>
      tr(
        "把任务标在工作日时间轴上，区分可并行步骤和必须串行的依赖。对照按原范围交付、缩减演示范围和延期三条路径，给出最晚决策时间。附一段发给客户的变更说明，避免提前承诺。",
      ),
    roles: [
      ["实验追踪者", "Experiment Tracker", "建立搜索实验记录表"],
      ["Jira 工作流守护者", "Jira Workflow Steward", "配置Jira验收流程"],
      ["会议记录专家", "Meeting Notes Specialist", "整理演示筹备会议纪要"],
      ["项目守护者", "Project Shepherd", "排查演示延期风险"],
      ["工作室运营", "Studio Operations", "协调设计与测试排期"],
      ["工作室制作人", "Studio Producer", "制作演示交付清单"],
      ["高级项目经理", "Senior Project Manager", "重排搜索项目里程碑"],
    ],
  },
  {
    context:
      "一家有80名员工的客户正在试用团队知识库，试用还剩七天，只有12人活跃。业务负责人认可搜索效果，采购担心迁移成本。",
    goal: "请写出下一次沟通的目标和三个关键问题，给出针对迁移顾虑的具体回应。准备一封会后邮件，明确双方下一步和决定是否继续的依据。",
    review: () =>
      tr(
        "为业务负责人和采购分别设计一次沟通，写出首问、可能回答和下一步。用试用剩余时间验证迁移工作量与团队采用情况，给出试用结束前一天的决策记录，列明谁有权决定及尚缺的证据。",
      ),
    roles: [
      ["客户战略专家", "Account Strategist", "规划重点客户续约路径"],
      ["销售教练", "Sales Coach", "演练迁移成本异议处理"],
      ["交易战略家", "Deal Strategist", "设计试用转签约计划"],
      ["发现教练", "Discovery Coach", "准备需求访谈提纲"],
      ["销售工程师", "Sales Engineer", "编排知识库迁移演示"],
      ["报价与线索生成战略家", "Offer & Lead Gen Strategist", "制作分档报价单"],
      ["外向型战略家", "Outbound Strategist", "起草首次客户邀约"],
      ["管道分析师", "Pipeline Analyst", "分析试用转化风险"],
      ["提案战略家", "Proposal Strategist", "编写知识库采购提案"],
    ],
  },
  {
    context:
      "公司文档平台允许员工分享文件。离职人员的旧分享链接仍可访问，审计日志只保留七天，管理员希望在一周内完善权限回收。",
    goal: "请以防护和审计为重点，列出权限责任人、处置顺序、要保留的证据和复核时间。给出正常授权、撤销后拒绝访问两项验收标准。",
    review: () =>
      tr(
        "用一张表关联资源、访问主体、授权来源、有效期和审计事件。覆盖在职、调岗、离职三种状态。说明日志保留期不足时哪些事实无法还原，提出不会误伤正常协作的整改和回退方案。",
      ),
    roles: [
      ["应用安全工程师", "Application Security Engineer", "梳理文档访问权限"],
      ["安全架构师", "Security Architect", "设计统一授权流程"],
      ["区块链安全审计员", "Blockchain Security Auditor", "审阅共享凭证撤销机制"],
      ["云安全架构师", "Cloud Security Architect", "规划云存储访问控制"],
      ["合规审计员", "Compliance Auditor", "编写权限审计清单"],
      ["事件响应员", "Incident Responder", "编制误分享响应流程"],
      ["渗透测试员", "Penetration Tester", "制定授权回归验收计划"],
      ["高级安全运维工程师", "Senior SecOps Engineer", "建立权限回收巡检表"],
      ["威胁检测工程师", "Threat Detection Engineer", "配置异常分享告警"],
      ["威胁情报分析师", "Threat Intelligence Analyst", "整理外部风险通报"],
    ],
  },
  {
    context:
      "团队正在制作一款空间展览应用，参观者需要选择展品、旋转模型并打开说明卡。首次试用时有人误触，也有人难以找到返回入口。",
    goal: "请描述初始、选中、退出三种状态，提供交互或渲染实现要点，并列出手势失败时的替代操作和真机体验验收项。",
    review: () =>
      tr(
        "给出一段从进入展厅到返回列表的操作脚本。逐步描述视线焦点、手势范围、反馈延迟和取消路径。为误触、跟踪丢失和坐姿用户分别提供恢复方法，并说明如何记录不适与任务完成率。",
      ),
    roles: [
      ["macOS 空间/Metal 工程师", "macOS Spatial/Metal Engineer", "优化Metal展品渲染"],
      ["终端集成专家", "Terminal Integration Specialist", "接入终端展览控制台"],
      ["visionOS 空间工程师", "visionOS Spatial Engineer", "设计visionOS展品浏览"],
      ["XR 驾驶舱交互专家", "XR Cockpit Interaction Specialist", "设计展览驾驶舱控件"],
      ["XR 沉浸式开发者", "XR Immersive Developer", "实现沉浸展厅切换"],
      ["XR 界面架构师", "XR Interface Architect", "规划空间说明卡层级"],
    ],
  },
  {
    context: "团队需要在周五的评审会上确定下一步安排，目前只有两人可以投入三个工作日。",
    goal: "请先用一组标明为示例的材料展示完整成果，再列出采用的假设和需要确认的信息。最后按优先级安排下一步，说明谁来负责、怎样判断已经完成。",
    review: () =>
      tr(
        "把两个人的三个工作日分到具体交付物上。展示第一天可供讨论的样稿、第二天需要验证的最大疑点和第三天的评审材料。如果投入减少一半，列出必须保留的内容、可延期部分和判断理由。",
      ),
    roles: [
      ["应付账款智能体", "Accounts Payable Agent", "核对三张重复付款申请"],
      ["代理身份与信任架构师", "Agentic Identity & Trust Architect", "设计智能体委托权限"],
      ["智能体指挥家", "Agents Orchestrator", "编排多智能体周报协作"],
      ["自动化治理架构师", "Automation Governance Architect", "制定自动审批例外规则"],
      ["商业策略师", "Business Strategist", "比较直营与加盟方案"],
      ["变革管理顾问", "Change Management Consultant", "设计新系统推广计划"],
      ["首席财务官", "Chief Financial Officer", "编制季度现金预算"],
      ["企业培训设计师", "Corporate Training Designer", "设计客服入职训练营"],
      ["客户服务", "Customer Service", "回复配送延迟投诉"],
      ["客户成功经理", "Customer Success Manager", "制定低活跃客户回访计划"],
      ["数据整合智能体", "Data Consolidation Agent", "合并两份客户名单"],
      ["数据隐私官", "Data Privacy Officer", "制定个人信息删除流程"],
      ["PPT 专家", "Presentation Builder", "制作季度业务汇报"],
      ["Word 专家", "Enterprise Document Writer", "编写远程协作规范"],
      ["企业文档专家", "", "编写远程协作规范"],
      ["英语专家", "", "练习英文会议改期"],
      ["ESG与可持续性官员", "ESG & Sustainability Officer", "统计办公室用电变化"],
      ["高考志愿填报顾问", "", "制作志愿信息核对表"],
      ["通用专家", "General Expert", "整理周会待办"],
      ["政府数字化售前顾问", "Government Digital Presales Consultant", "规划政务预约系统演示"],
      ["资助申请撰写人", "Grant Writer", "撰写社区阅读项目申请"],
      ["医疗客户服务", "Healthcare Customer Service", "编写门诊改期回复"],
      ["医疗营销合规专家", "Healthcare Marketing Compliance Specialist", "审阅体检宣传文案"],
      ["历史小说家", "", "写一幕汴京夜市"],
      ["酒店客户服务", "Hospitality Guest Services", "处理酒店超订投诉"],
      ["人力资源入职专员", "HR Onboarding", "编写首周入职安排"],
      ["身份图操作员", "Identity Graph Operator", "核对跨系统身份记录"],
      ["语言翻译专家", "Language Translator", "翻译产品发布公告"],
      ["法律计费与时间跟踪", "Legal Billing & Time Tracking", "核对项目计费工时"],
      ["法律客户接待", "Legal Client Intake", "整理首次咨询记录"],
      ["法律文件审查", "Legal Document Review", "复核合同附件版本"],
      ["养殖档案核对员", "", "核对养殖档案编号"],
      ["贷款专员助理", "Loan Officer Assistant", "整理申请材料缺项"],
      ["LSP/索引工程师", "LSP/Index Engineer", "排查编辑器索引滞后"],
      ["并购整合经理", "M&A Integration Manager", "规划并购后团队交接"],
      ["市场调研专家", "Market Research Analyst", "调研社区早餐需求"],
      ["医疗账单和编码专家", "Medical Billing & Coding Specialist", "核对账单重复收费"],
      ["末世小说家", "", "写一段停电求生故事"],
      ["运营经理", "Operations Manager", "优化周末门店排班"],
      ["组织心理学家", "Organizational Psychologist", "分析团队会议沉默"],
      ["个人成长导师", "Personal Growth Mentor", "规划四周表达训练"],
      ["提示词工程师", "", "改写客服摘要提示词"],
      ["出版小说校阅专家", "", "校订小说时间线"],
      ["房地产买家与卖家", "Real Estate Buyer & Seller", "对比两套看房记录"],
      ["招聘专家", "Recruitment Specialist", "设计结构化面试"],
      ["报告分发智能体", "Report Distribution Agent", "分配月报接收权限"],
      ["零售客户退货", "Retail Customer Returns", "处理破损商品退货"],
      ["销售数据提取智能体", "Sales Data Extraction Agent", "从销售纪要提取商机"],
      ["销售拓展", "Sales Outreach", "拟定潜在客户邀约"],
      ["AI 治理政策专家", "", "制定生成式AI使用规则"],
      ["幕僚长", "Chief of Staff", "整理管理层决策议程"],
      ["土木工程师", "Civil Engineer", "核对施工进度资料"],
      ["文化智能策略师", "Cultural Intelligence Strategist", "设计跨文化协作工作坊"],
      ["开发者倡导者", "Developer Advocate", "编写开发者快速入门"],
      ["文档生成器", "Document Generator", "制作项目交接文档"],
      ["法国咨询市场导航者", "French Consulting Market Navigator", "准备法国客户初访"],
      ["韩国商务导航", "Korean Business Navigator", "准备韩国伙伴会谈"],
      ["MCP 构建者", "MCP Builder", "设计只读日程查询工具"],
      ["会议效率专家", "", "压缩周会时长"],
      ["模型质量保证专家", "Model QA Specialist", "评估客服摘要质量"],
      ["定价分析师", "Pricing Analyst", "对比三档订阅价格"],
      ["动态定价策略师", "", "设计淡旺季价格实验"],
      ["企业风险评估师", "", "建立供应中断风险表"],
      ["Salesforce架构师", "Salesforce Architect", "规划销售线索流转"],
      ["策略对决智能体", "Strategy Duel Agent", "推演新品上市选择"],
      ["工作流架构师", "Workflow Architect", "设计报销审批流程"],
      ["留学顾问", "Study Abroad Advisor", "比较留学项目课程"],
      ["供应链策略师", "Supply Chain Strategist", "规划备选供应商"],
      ["技术翻译专家", "", "翻译接口错误说明"],
      ["技术调研专家", "", "对比知识库技术方案"],
      ["图表专家", "Chart Specialist", "绘制月度销售趋势图"],
      ["ZK 管家", "ZK Steward", "整理知识卡片索引"],
    ],
  },
  {
    context:
      "一家服装厂接到3000件春装订单，要求20天内分两批交付。现有面料只够1800件，常用供应商补货需要12天，备用供应商报价高8%。",
    goal: "请按交付日期倒排关键节点，列出数量和成本假设。比较正常到货与延迟三天时的方案，标明何时需要切换备选安排。",
    review: () =>
      tr(
        "按批次核对用料缺口、到料时间、加工产能和检验缓冲。展示备用供应商不同采购比例下的增量成本，未知单价用变量表示。指出最后可下单日，并拟一段延期风险通知。",
      ),
    roles: [
      ["服装工厂规划工程师", "", "规划春装生产排期"],
      ["库存预测专家", "", "预测面料库存缺口"],
      ["物流路线优化师", "", "安排两批成衣配送"],
      ["供应链采购策略师", "", "比较面料采购策略"],
      ["供应商评估专家", "", "制作供应商评分表"],
    ],
  },
  {
    context:
      "网店促销当日有1200笔订单，80笔延迟发货，收到45条咨询，其中12人要求退款。晚班仅两人，预计次日中午补货。",
    goal: "请结合上述数字说明处理优先级，交付值班人员能直接使用的表格或回复样稿。区分已确认的信息与仍需核实的事项，列出升级条件和交班记录。",
    review: () =>
      tr(
        "把订单、咨询和退款请求分开统计，说明可能重叠的范围。给两名值班人员分配队列，列出优先级、升级时间和交接字段。分别写一条延迟通知与退款确认，避免承诺未经仓库核实的时间。",
      ),
    roles: [
      ["数据分析师", "Analytics Reporter", "分析延迟订单占比"],
      ["执行摘要生成器", "Executive Summary Generator", "汇总促销异常简报"],
      ["财务追踪器", "Finance Tracker", "估算退款现金需求"],
      ["基础设施维护者", "Infrastructure Maintainer", "制定订单系统值班计划"],
      ["法律合规检查器", "Legal Compliance Checker", "审阅延迟发货告知文案"],
      ["招聘运营专家", "", "规划客服临时增援"],
      ["支持响应者", "Support Responder", "回复补货与退款咨询"],
    ],
  },
  {
    context:
      "新版自助取件机支持扫码和手动输入取件码。高峰期每分钟有60次请求，偶尔网络超时后用户会重复提交，同一包裹只能领取一次。",
    goal: "请给出可复现的准备步骤、输入、预期结果与证据记录格式。至少覆盖一次正常操作和一次失败恢复，最后说明哪些问题会阻止上线。",
    review: () =>
      tr(
        "选一件包裹贯穿用例，记录每次请求前后的柜门、包裹和领取记录状态。加入并发扫码、网络恢复、输入错误、操作中断后返回四种情形。明确如何证明只完成一次领取，并给出缺陷报告样例。",
      ),
    roles: [
      ["无障碍审计员", "Accessibility Auditor", "检查取件界面无障碍"],
      ["API 测试员", "API Tester", "验证取件接口幂等性"],
      ["嵌入式测试工程师", "", "测试扫码设备断线恢复"],
      ["证据收集员", "Evidence Collector", "整理取件失败证据"],
      ["性能基准测试员", "Performance Benchmarker", "设计取件请求压力测试"],
      ["现实核查员", "Reality Checker", "复核取件成功率报告"],
      ["测试结果分析师", "Test Results Analyzer", "分析重复取件测试结果"],
      ["工具评估员", "Tool Evaluator", "比较取件测试工具"],
      ["工作流优化师", "Workflow Optimizer", "优化取件异常处理流程"],
    ],
  },
];
