// 由 scripts/gen_api_contract.py 生成，不要手改。
//
// 每条断言表达：后端 schema 的返回值必须能被前端类型安全接收。
// 带 @ts-expect-error 的是已知不一致（见 scripts/api-contract-baseline.json，
// 每条都写了原因）；修好之后 tsc 会报「未使用的 @ts-expect-error」，
// 提示把它从 baseline 删掉。
import type {components} from "./schema";
import type {
  AdminOverview,
  Agent,
  AgentAccess,
  AgentCapabilityReadiness,
  AgentRelease,
  AgentRestoreResult,
  AgentTemplate,
  AgentTemplateDivision,
  AgentTemplateList,
  AgentVersion,
  ApprovalFlow,
  ApprovalFlowStep,
  ArtifactPreview,
  AuditLog,
  AuditVerifyResult,
  BotCreatorProvider,
  BotCreatorSession,
  BridgeAgent,
  BridgeAgentGroup,
  BridgeApprovalGroup,
  BridgeConnection,
  BridgeTestResult,
  BrowserScreenshot,
  BrowserSession,
  CapabilityBlock,
  Channel,
  ChannelField,
  ChannelKind,
  ChannelProbeResult,
  ConfidentialitySettings,
  Connector,
  ConnectorCredentialField,
  ConnectorInstance,
  Conversation,
  ConversationVersion,
  CrawlFile,
  CrawlJob,
  CrawlPage,
  CronJob,
  DegradationReport,
  EgressDestination,
  ExpertInstallResult,
  ExpertPackage,
  ExpertPackageDetail,
  ExpertUninstallResult,
  FlowReport,
  FlowReportAction,
  FlowReportDestination,
  FlowReportLevel,
  GitCommit,
  GitDiff,
  GitFileChange,
  GitRepository,
  GitRoots,
  GitStatus,
  GoalPlan,
  GoalPlanHandoff,
  GuardrailPolicy,
  GuardrailPolicySnapshotRead,
  ImpersonationGrant,
  IndexJob,
  Invitation,
  KnowledgeBase,
  KnowledgeDocument,
  KnowledgeDocumentMetadata,
  KnowledgeDocumentText,
  KnowledgeFolder,
  KnowledgeFolderSyncEntry,
  KnowledgeGraphAlias,
  KnowledgeGraphAliasPreview,
  KnowledgeGraphAliasSuggestion,
  KnowledgeGraphChunk,
  KnowledgeGraphCommunity,
  KnowledgeGraphEdge,
  KnowledgeGraphEntity,
  KnowledgeGraphEntityDetail,
  KnowledgeGraphJob,
  KnowledgeGraphNode,
  KnowledgeGraphRelation,
  KnowledgeGraphSearchResponse,
  KnowledgeGraphStats,
  KnowledgeGraphStatus,
  KnowledgeGraphView,
  KnowledgePassage,
  KnowledgeSearchDiagnostics,
  KnowledgeSearchHit,
  KnowledgeSearchResponse,
  MarketPlugin,
  McpMarketEntry,
  McpServer,
  McpServerList,
  Me,
  Membership,
  Memory,
  MemoryCandidate,
  MemoryDetail,
  MemoryEvidence,
  MemoryToken,
  Message,
  MessageAttachmentRead,
  MessageCitation,
  ModelCapabilities,
  NetworkEgressEvent,
  OcrStatus,
  Persona,
  PersonaList,
  PersonaPreview,
  Plugin,
  PluginApp,
  PluginConfig,
  PluginConfigField,
  PluginHookBinding,
  PluginHookList,
  PolicyRule,
  PreferenceRead,
  Profile,
  ProviderPreset,
  QuickPrompt,
  QuotaStatus,
  ResourceGrant,
  RetentionPolicies,
  RetentionPolicy,
  Run,
  RunEvent,
  RuntimeSettingItem,
  RuntimeSettingsEffective,
  RuntimeSettingsRead,
  Secret,
  SemanticCacheStats,
  SendMessageResponse,
  Skill,
  SkillHubEntry,
  SkillPackage,
  SlashExecuteResult,
  Team,
  TeamMember,
  Tenant,
  TerminalSession,
  TerminalSessionCommand,
  TerminalSessionFile,
  Tool,
  ToolInvocation,
  UsageBucket,
  UsageOverview,
  UserGroup,
  UserGroupMember,
  WorkflowDefinition,
  WorkflowExecutionDetail,
  WorkspaceChange,
  WorkspaceChanges,
  WorkspaceEntry,
  WorkspaceListing,
} from "../types";

type S = components["schemas"];
type Expect<T extends true> = T;
type Extends<A, B> = A extends B ? true : false;
// FastAPI 的 response_model 一定会输出带默认值的字段，schema 里的 optional
// 是「入参可省」而不是「响应可缺」；比较前把 undefined 递归剥掉。
type DeepDefined<T> = T extends (infer U)[] ? DeepDefined<U>[] : T extends object ? {[K in keyof T]-?: DeepDefined<Exclude<T[K], undefined>>} : T;

type _AdminOverview = Expect<Extends<DeepDefined<S["AdminOverview"]>, AdminOverview>>;
type _Agent = Expect<Extends<DeepDefined<S["AgentRead"]>, Agent>>;
type _AgentAccess = Expect<Extends<DeepDefined<S["AgentAccessRead"]>, AgentAccess>>;
type _AgentCapabilityReadiness = Expect<Extends<DeepDefined<S["AgentCapabilityReadinessRead"]>, AgentCapabilityReadiness>>;
type _AgentRelease = Expect<Extends<DeepDefined<S["AgentReleaseRead"]>, AgentRelease>>;
type _AgentRestoreResult = Expect<Extends<DeepDefined<S["AgentRestoreResult"]>, AgentRestoreResult>>;
type _AgentTemplate = Expect<Extends<DeepDefined<S["AgentTemplateRead"]>, AgentTemplate>>;
type _AgentTemplateDivision = Expect<Extends<DeepDefined<S["AgentTemplateDivisionRead"]>, AgentTemplateDivision>>;
type _AgentTemplateList = Expect<Extends<DeepDefined<S["AgentTemplateListRead"]>, AgentTemplateList>>;
type _AgentVersion = Expect<Extends<DeepDefined<S["AgentVersionRead"]>, AgentVersion>>;
type _ApprovalFlow = Expect<Extends<DeepDefined<S["ApprovalFlowRead"]>, ApprovalFlow>>;
type _ApprovalFlowStep = Expect<Extends<DeepDefined<S["ApprovalFlowStepRead"]>, ApprovalFlowStep>>;
type _ArtifactPreview = Expect<Extends<DeepDefined<S["ArtifactPreviewRead"]>, ArtifactPreview>>;
type _AuditLog = Expect<Extends<DeepDefined<S["AuditLogRead"]>, AuditLog>>;
type _AuditVerifyResult = Expect<Extends<DeepDefined<S["AuditVerifyResult"]>, AuditVerifyResult>>;
type _BotCreatorProvider = Expect<Extends<DeepDefined<S["BotCreatorProviderRead"]>, BotCreatorProvider>>;
type _BotCreatorSession = Expect<Extends<DeepDefined<S["BotCreatorSessionRead"]>, BotCreatorSession>>;
type _BridgeAgent = Expect<Extends<DeepDefined<S["BridgeAgentRead"]>, BridgeAgent>>;
type _BridgeAgentGroup = Expect<Extends<DeepDefined<S["BridgeAgentGroup"]>, BridgeAgentGroup>>;
type _BridgeApprovalGroup = Expect<Extends<DeepDefined<S["BridgeApprovalGroup"]>, BridgeApprovalGroup>>;
type _BridgeConnection = Expect<Extends<DeepDefined<S["BridgeConnectionRead"]>, BridgeConnection>>;
type _BridgeTestResult = Expect<Extends<DeepDefined<S["BridgeTestResult"]>, BridgeTestResult>>;
type _BrowserScreenshot = Expect<Extends<DeepDefined<S["BrowserScreenshotRead"]>, BrowserScreenshot>>;
type _BrowserSession = Expect<Extends<DeepDefined<S["BrowserSessionRead"]>, BrowserSession>>;
type _CapabilityBlock = Expect<Extends<DeepDefined<S["CapabilityBlock"]>, CapabilityBlock>>;
type _Channel = Expect<Extends<DeepDefined<S["ChannelRead"]>, Channel>>;
type _ChannelField = Expect<Extends<DeepDefined<S["ChannelFieldRead"]>, ChannelField>>;
type _ChannelKind = Expect<Extends<DeepDefined<S["ChannelKindRead"]>, ChannelKind>>;
type _ChannelProbeResult = Expect<Extends<DeepDefined<S["ChannelProbeResult"]>, ChannelProbeResult>>;
type _ConfidentialitySettings = Expect<Extends<DeepDefined<S["ConfidentialitySettingsRead"]>, ConfidentialitySettings>>;
type _Connector = Expect<Extends<DeepDefined<S["ConnectorRead"]>, Connector>>;
type _ConnectorCredentialField = Expect<Extends<DeepDefined<S["ConnectorCredentialFieldRead"]>, ConnectorCredentialField>>;
type _ConnectorInstance = Expect<Extends<DeepDefined<S["ConnectorInstanceRead"]>, ConnectorInstance>>;
type _Conversation = Expect<Extends<DeepDefined<S["ConversationRead"]>, Conversation>>;
type _ConversationVersion = Expect<Extends<DeepDefined<S["ConversationVersionRead"]>, ConversationVersion>>;
type _CrawlFile = Expect<Extends<DeepDefined<S["CrawlFileRead"]>, CrawlFile>>;
type _CrawlJob = Expect<Extends<DeepDefined<S["CrawlJobRead"]>, CrawlJob>>;
type _CrawlPage = Expect<Extends<DeepDefined<S["CrawlPageRead"]>, CrawlPage>>;
type _CronJob = Expect<Extends<DeepDefined<S["CronJobRead"]>, CronJob>>;
type _DegradationReport = Expect<Extends<DeepDefined<S["DegradationReportRead"]>, DegradationReport>>;
type _EgressDestination = Expect<Extends<DeepDefined<S["EgressDestinationRead"]>, EgressDestination>>;
type _ExpertInstallResult = Expect<Extends<DeepDefined<S["ExpertInstallResult"]>, ExpertInstallResult>>;
type _ExpertPackage = Expect<Extends<DeepDefined<S["ExpertPackageRead"]>, ExpertPackage>>;
type _ExpertPackageDetail = Expect<Extends<DeepDefined<S["ExpertPackageDetail"]>, ExpertPackageDetail>>;
type _ExpertUninstallResult = Expect<Extends<DeepDefined<S["ExpertUninstallResult"]>, ExpertUninstallResult>>;
type _FlowReport = Expect<Extends<DeepDefined<S["FlowReportRead"]>, FlowReport>>;
type _FlowReportAction = Expect<Extends<DeepDefined<S["FlowReportAction"]>, FlowReportAction>>;
type _FlowReportDestination = Expect<Extends<DeepDefined<S["FlowReportDestination"]>, FlowReportDestination>>;
type _FlowReportLevel = Expect<Extends<DeepDefined<S["FlowReportLevel"]>, FlowReportLevel>>;
type _GitCommit = Expect<Extends<DeepDefined<S["GitCommitRead"]>, GitCommit>>;
type _GitDiff = Expect<Extends<DeepDefined<S["GitDiffRead"]>, GitDiff>>;
type _GitFileChange = Expect<Extends<DeepDefined<S["GitFileChangeRead"]>, GitFileChange>>;
type _GitRepository = Expect<Extends<DeepDefined<S["GitRepositoryRead"]>, GitRepository>>;
type _GitRoots = Expect<Extends<DeepDefined<S["GitRootsRead"]>, GitRoots>>;
type _GitStatus = Expect<Extends<DeepDefined<S["GitStatusRead"]>, GitStatus>>;
type _GoalPlan = Expect<Extends<DeepDefined<S["GoalPlanRead"]>, GoalPlan>>;
type _GoalPlanHandoff = Expect<Extends<DeepDefined<S["GoalPlanHandoffRead"]>, GoalPlanHandoff>>;
type _GuardrailPolicy = Expect<Extends<DeepDefined<S["GuardrailPolicyRead"]>, GuardrailPolicy>>;
type _GuardrailPolicySnapshotRead = Expect<Extends<DeepDefined<S["GuardrailPolicySnapshotRead"]>, GuardrailPolicySnapshotRead>>;
type _ImpersonationGrant = Expect<Extends<DeepDefined<S["ImpersonationGrantRead"]>, ImpersonationGrant>>;
type _IndexJob = Expect<Extends<DeepDefined<S["IndexJobRead"]>, IndexJob>>;
type _Invitation = Expect<Extends<DeepDefined<S["InvitationRead"]>, Invitation>>;
type _KnowledgeBase = Expect<Extends<DeepDefined<S["KnowledgeBaseRead"]>, KnowledgeBase>>;
type _KnowledgeDocument = Expect<Extends<DeepDefined<S["KnowledgeDocumentRead"]>, KnowledgeDocument>>;
type _KnowledgeDocumentMetadata = Expect<Extends<DeepDefined<S["KnowledgeDocumentMetadata"]>, KnowledgeDocumentMetadata>>;
type _KnowledgeDocumentText = Expect<Extends<DeepDefined<S["KnowledgeDocumentTextRead"]>, KnowledgeDocumentText>>;
type _KnowledgeFolder = Expect<Extends<DeepDefined<S["KnowledgeFolderRead"]>, KnowledgeFolder>>;
type _KnowledgeFolderSyncEntry = Expect<Extends<DeepDefined<S["KnowledgeFolderSyncEntry"]>, KnowledgeFolderSyncEntry>>;
type _KnowledgeGraphAlias = Expect<Extends<DeepDefined<S["KnowledgeGraphAliasRead"]>, KnowledgeGraphAlias>>;
type _KnowledgeGraphAliasPreview = Expect<Extends<DeepDefined<S["KnowledgeGraphAliasPreview"]>, KnowledgeGraphAliasPreview>>;
type _KnowledgeGraphAliasSuggestion = Expect<Extends<DeepDefined<S["KnowledgeGraphAliasSuggestion"]>, KnowledgeGraphAliasSuggestion>>;
type _KnowledgeGraphChunk = Expect<Extends<DeepDefined<S["KnowledgeGraphChunkRead"]>, KnowledgeGraphChunk>>;
type _KnowledgeGraphCommunity = Expect<Extends<DeepDefined<S["KnowledgeGraphCommunityRead"]>, KnowledgeGraphCommunity>>;
type _KnowledgeGraphEdge = Expect<Extends<DeepDefined<S["KnowledgeGraphEdge"]>, KnowledgeGraphEdge>>;
type _KnowledgeGraphEntity = Expect<Extends<DeepDefined<S["KnowledgeGraphEntityRead"]>, KnowledgeGraphEntity>>;
type _KnowledgeGraphEntityDetail = Expect<Extends<DeepDefined<S["KnowledgeGraphEntityDetail"]>, KnowledgeGraphEntityDetail>>;
type _KnowledgeGraphJob = Expect<Extends<DeepDefined<S["KnowledgeGraphJobRead"]>, KnowledgeGraphJob>>;
type _KnowledgeGraphNode = Expect<Extends<DeepDefined<S["KnowledgeGraphNode"]>, KnowledgeGraphNode>>;
type _KnowledgeGraphRelation = Expect<Extends<DeepDefined<S["KnowledgeGraphRelationRead"]>, KnowledgeGraphRelation>>;
type _KnowledgeGraphSearchResponse = Expect<Extends<DeepDefined<S["KnowledgeGraphSearchResponse"]>, KnowledgeGraphSearchResponse>>;
type _KnowledgeGraphStats = Expect<Extends<DeepDefined<S["KnowledgeGraphStats"]>, KnowledgeGraphStats>>;
type _KnowledgeGraphStatus = Expect<Extends<DeepDefined<S["KnowledgeGraphStatus"]>, KnowledgeGraphStatus>>;
type _KnowledgeGraphView = Expect<Extends<DeepDefined<S["KnowledgeGraphView"]>, KnowledgeGraphView>>;
type _KnowledgePassage = Expect<Extends<DeepDefined<S["KnowledgePassage"]>, KnowledgePassage>>;
type _KnowledgeSearchDiagnostics = Expect<Extends<DeepDefined<S["KnowledgeSearchDiagnostics"]>, KnowledgeSearchDiagnostics>>;
type _KnowledgeSearchHit = Expect<Extends<DeepDefined<S["KnowledgeSearchHit"]>, KnowledgeSearchHit>>;
type _KnowledgeSearchResponse = Expect<Extends<DeepDefined<S["KnowledgeSearchResponse"]>, KnowledgeSearchResponse>>;
type _MarketPlugin = Expect<Extends<DeepDefined<S["MarketPluginRead"]>, MarketPlugin>>;
type _McpMarketEntry = Expect<Extends<DeepDefined<S["McpMarketEntryRead"]>, McpMarketEntry>>;
type _McpServer = Expect<Extends<DeepDefined<S["McpServerRead"]>, McpServer>>;
type _McpServerList = Expect<Extends<DeepDefined<S["McpServerListRead"]>, McpServerList>>;
type _Me = Expect<Extends<DeepDefined<S["MeRead"]>, Me>>;
type _Membership = Expect<Extends<DeepDefined<S["MembershipRead"]>, Membership>>;
type _Memory = Expect<Extends<DeepDefined<S["MemoryRead"]>, Memory>>;
type _MemoryCandidate = Expect<Extends<DeepDefined<S["MemoryCandidateRead"]>, MemoryCandidate>>;
type _MemoryDetail = Expect<Extends<DeepDefined<S["MemoryDetailRead"]>, MemoryDetail>>;
type _MemoryEvidence = Expect<Extends<DeepDefined<S["MemoryEvidenceRead"]>, MemoryEvidence>>;
type _MemoryToken = Expect<Extends<DeepDefined<S["MemoryTokenRead"]>, MemoryToken>>;
type _Message = Expect<Extends<DeepDefined<S["MessageRead"]>, Message>>;
type _MessageAttachmentRead = Expect<Extends<DeepDefined<S["MessageAttachmentRead"]>, MessageAttachmentRead>>;
type _MessageCitation = Expect<Extends<DeepDefined<S["MessageCitation"]>, MessageCitation>>;
type _ModelCapabilities = Expect<Extends<DeepDefined<S["ModelCapabilities"]>, ModelCapabilities>>;
type _NetworkEgressEvent = Expect<Extends<DeepDefined<S["NetworkEgressEventRead"]>, NetworkEgressEvent>>;
type _OcrStatus = Expect<Extends<DeepDefined<S["OcrStatusRead"]>, OcrStatus>>;
type _Persona = Expect<Extends<DeepDefined<S["PersonaRead"]>, Persona>>;
type _PersonaList = Expect<Extends<DeepDefined<S["PersonaListRead"]>, PersonaList>>;
type _PersonaPreview = Expect<Extends<DeepDefined<S["PersonaPreviewRead"]>, PersonaPreview>>;
type _Plugin = Expect<Extends<DeepDefined<S["PluginRead"]>, Plugin>>;
type _PluginApp = Expect<Extends<DeepDefined<S["PluginAppRead"]>, PluginApp>>;
type _PluginConfig = Expect<Extends<DeepDefined<S["PluginConfigRead"]>, PluginConfig>>;
type _PluginConfigField = Expect<Extends<DeepDefined<S["PluginConfigFieldRead"]>, PluginConfigField>>;
type _PluginHookBinding = Expect<Extends<DeepDefined<S["PluginHookBindingRead"]>, PluginHookBinding>>;
type _PluginHookList = Expect<Extends<DeepDefined<S["PluginHookListRead"]>, PluginHookList>>;
type _PolicyRule = Expect<Extends<DeepDefined<S["PolicyRuleRead"]>, PolicyRule>>;
type _PreferenceRead = Expect<Extends<DeepDefined<S["PreferenceRead"]>, PreferenceRead>>;
type _Profile = Expect<Extends<DeepDefined<S["ProfileRead"]>, Profile>>;
type _ProviderPreset = Expect<Extends<DeepDefined<S["ProviderPresetRead"]>, ProviderPreset>>;
type _QuickPrompt = Expect<Extends<DeepDefined<S["QuickPromptRead"]>, QuickPrompt>>;
type _QuotaStatus = Expect<Extends<DeepDefined<S["QuotaStatusRead"]>, QuotaStatus>>;
type _ResourceGrant = Expect<Extends<DeepDefined<S["ResourceGrantRead"]>, ResourceGrant>>;
type _RetentionPolicies = Expect<Extends<DeepDefined<S["RetentionPoliciesRead"]>, RetentionPolicies>>;
type _RetentionPolicy = Expect<Extends<DeepDefined<S["RetentionPolicyRead"]>, RetentionPolicy>>;
type _Run = Expect<Extends<DeepDefined<S["RunRead"]>, Run>>;
type _RunEvent = Expect<Extends<DeepDefined<S["RunEventRead"]>, RunEvent>>;
type _RuntimeSettingItem = Expect<Extends<DeepDefined<S["RuntimeSettingItem"]>, RuntimeSettingItem>>;
type _RuntimeSettingsEffective = Expect<Extends<DeepDefined<S["RuntimeSettingsEffectiveRead"]>, RuntimeSettingsEffective>>;
type _RuntimeSettingsRead = Expect<Extends<DeepDefined<S["RuntimeSettingsRead"]>, RuntimeSettingsRead>>;
type _Secret = Expect<Extends<DeepDefined<S["SecretRead"]>, Secret>>;
type _SemanticCacheStats = Expect<Extends<DeepDefined<S["SemanticCacheStatsRead"]>, SemanticCacheStats>>;
type _SendMessageResponse = Expect<Extends<DeepDefined<S["SendMessageResponse"]>, SendMessageResponse>>;
type _Skill = Expect<Extends<DeepDefined<S["SkillRead"]>, Skill>>;
type _SkillHubEntry = Expect<Extends<DeepDefined<S["SkillHubEntryRead"]>, SkillHubEntry>>;
type _SkillPackage = Expect<Extends<DeepDefined<S["SkillPackageRead"]>, SkillPackage>>;
type _SlashExecuteResult = Expect<Extends<DeepDefined<S["SlashExecuteResult"]>, SlashExecuteResult>>;
type _Team = Expect<Extends<DeepDefined<S["TeamRead"]>, Team>>;
type _TeamMember = Expect<Extends<DeepDefined<S["TeamMemberRead"]>, TeamMember>>;
type _Tenant = Expect<Extends<DeepDefined<S["TenantRead"]>, Tenant>>;
type _TerminalSession = Expect<Extends<DeepDefined<S["TerminalSessionRead"]>, TerminalSession>>;
type _TerminalSessionCommand = Expect<Extends<DeepDefined<S["TerminalSessionCommand"]>, TerminalSessionCommand>>;
type _TerminalSessionFile = Expect<Extends<DeepDefined<S["TerminalSessionFile"]>, TerminalSessionFile>>;
type _Tool = Expect<Extends<DeepDefined<S["ToolRead"]>, Tool>>;
type _ToolInvocation = Expect<Extends<DeepDefined<S["ToolInvocationRead"]>, ToolInvocation>>;
type _UsageBucket = Expect<Extends<DeepDefined<S["UsageBucketRead"]>, UsageBucket>>;
type _UsageOverview = Expect<Extends<DeepDefined<S["UsageOverviewRead"]>, UsageOverview>>;
type _UserGroup = Expect<Extends<DeepDefined<S["UserGroupRead"]>, UserGroup>>;
type _UserGroupMember = Expect<Extends<DeepDefined<S["UserGroupMemberRead"]>, UserGroupMember>>;
type _WorkflowDefinition = Expect<Extends<DeepDefined<S["WorkflowDefinitionRead"]>, WorkflowDefinition>>;
// @ts-expect-error baseline: WorkflowExecutionDetail — DSL 的 output/node_outputs 可透传任意对象；表单、审批、延时和子流程状态仍需分别声明响应结构。
type _WorkflowExecutionDetail = Expect<Extends<DeepDefined<S["WorkflowExecutionDetailRead"]>, WorkflowExecutionDetail>>;
type _WorkspaceChange = Expect<Extends<DeepDefined<S["WorkspaceChangeRead"]>, WorkspaceChange>>;
type _WorkspaceChanges = Expect<Extends<DeepDefined<S["WorkspaceChangesRead"]>, WorkspaceChanges>>;
type _WorkspaceEntry = Expect<Extends<DeepDefined<S["WorkspaceEntryRead"]>, WorkspaceEntry>>;
type _WorkspaceListing = Expect<Extends<DeepDefined<S["WorkspaceListingRead"]>, WorkspaceListing>>;
