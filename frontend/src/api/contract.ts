// 由 scripts/gen_api_contract.py 生成，不要手改。
//
// 每条断言表达：后端 schema 的返回值必须能被前端类型安全接收。
// 带 @ts-expect-error 的是已知不一致（见 scripts/api-contract-baseline.json）；
// 修好之后 tsc 会报「未使用的 @ts-expect-error」，提示把它从 baseline 删掉。
import type {components} from "./schema";
import type {
  AdminOverview,
  Agent,
  AgentRelease,
  AgentRestoreResult,
  AgentTemplate,
  AgentTemplateDivision,
  AgentTemplateList,
  AgentTool,
  AgentVersion,
  ApprovalFlow,
  ApprovalFlowStep,
  ArtifactPreview,
  AuditLog,
  AuditVerifyResult,
  BrowserScreenshot,
  BrowserSession,
  CapabilityBlock,
  Channel,
  ChannelField,
  ChannelKind,
  ChannelProbeResult,
  ConfidentialitySettings,
  Conversation,
  ConversationVersion,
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
  GuardrailPolicy,
  ImpersonationGrant,
  IndexJob,
  Invitation,
  KnowledgeBase,
  KnowledgeDocument,
  KnowledgeDocumentMetadata,
  KnowledgeDocumentText,
  KnowledgeFolder,
  KnowledgeFolderSyncEntry,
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
  MessageCitation,
  ModelCapabilities,
  OcrStatus,
  Persona,
  PersonaList,
  PersonaPreview,
  Plugin,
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
  UsageBucket,
  UsageOverview,
  WorkflowDefinition,
  WorkflowExecutionDetail,
} from "../types";

type S = components["schemas"];
type Expect<T extends true> = T;
type Extends<A, B> = A extends B ? true : false;

type _AdminOverview = Expect<Extends<S["AdminOverview"], AdminOverview>>;
type _Agent = Expect<Extends<S["AgentRead"], Agent>>;
type _AgentRelease = Expect<Extends<S["AgentReleaseRead"], AgentRelease>>;
// @ts-expect-error baseline: AgentRestoreResult 与后端 schema 形状不一致
type _AgentRestoreResult = Expect<Extends<S["AgentRestoreResult"], AgentRestoreResult>>;
type _AgentTemplate = Expect<Extends<S["AgentTemplateRead"], AgentTemplate>>;
type _AgentTemplateDivision = Expect<Extends<S["AgentTemplateDivisionRead"], AgentTemplateDivision>>;
type _AgentTemplateList = Expect<Extends<S["AgentTemplateListRead"], AgentTemplateList>>;
type _AgentTool = Expect<Extends<S["AgentToolRead"], AgentTool>>;
type _AgentVersion = Expect<Extends<S["AgentVersionRead"], AgentVersion>>;
// @ts-expect-error baseline: ApprovalFlow 与后端 schema 形状不一致
type _ApprovalFlow = Expect<Extends<S["ApprovalFlowRead"], ApprovalFlow>>;
// @ts-expect-error baseline: ApprovalFlowStep 与后端 schema 形状不一致
type _ApprovalFlowStep = Expect<Extends<S["ApprovalFlowStepRead"], ApprovalFlowStep>>;
type _ArtifactPreview = Expect<Extends<S["ArtifactPreviewRead"], ArtifactPreview>>;
type _AuditLog = Expect<Extends<S["AuditLogRead"], AuditLog>>;
// @ts-expect-error baseline: AuditVerifyResult 与后端 schema 形状不一致
type _AuditVerifyResult = Expect<Extends<S["AuditVerifyResult"], AuditVerifyResult>>;
// @ts-expect-error baseline: BrowserScreenshot 与后端 schema 形状不一致
type _BrowserScreenshot = Expect<Extends<S["BrowserScreenshotRead"], BrowserScreenshot>>;
// @ts-expect-error baseline: BrowserSession 与后端 schema 形状不一致
type _BrowserSession = Expect<Extends<S["BrowserSessionRead"], BrowserSession>>;
type _CapabilityBlock = Expect<Extends<S["CapabilityBlock"], CapabilityBlock>>;
type _Channel = Expect<Extends<S["ChannelRead"], Channel>>;
type _ChannelField = Expect<Extends<S["ChannelFieldRead"], ChannelField>>;
type _ChannelKind = Expect<Extends<S["ChannelKindRead"], ChannelKind>>;
type _ChannelProbeResult = Expect<Extends<S["ChannelProbeResult"], ChannelProbeResult>>;
// @ts-expect-error baseline: ConfidentialitySettings 与后端 schema 形状不一致
type _ConfidentialitySettings = Expect<Extends<S["ConfidentialitySettingsRead"], ConfidentialitySettings>>;
type _Conversation = Expect<Extends<S["ConversationRead"], Conversation>>;
// @ts-expect-error baseline: ConversationVersion 与后端 schema 形状不一致
type _ConversationVersion = Expect<Extends<S["ConversationVersionRead"], ConversationVersion>>;
// @ts-expect-error baseline: CronJob 与后端 schema 形状不一致
type _CronJob = Expect<Extends<S["CronJobRead"], CronJob>>;
type _DegradationReport = Expect<Extends<S["DegradationReportRead"], DegradationReport>>;
type _EgressDestination = Expect<Extends<S["EgressDestinationRead"], EgressDestination>>;
type _ExpertInstallResult = Expect<Extends<S["ExpertInstallResult"], ExpertInstallResult>>;
// @ts-expect-error baseline: ExpertPackage 与后端 schema 形状不一致
type _ExpertPackage = Expect<Extends<S["ExpertPackageRead"], ExpertPackage>>;
// @ts-expect-error baseline: ExpertPackageDetail 与后端 schema 形状不一致
type _ExpertPackageDetail = Expect<Extends<S["ExpertPackageDetail"], ExpertPackageDetail>>;
type _ExpertUninstallResult = Expect<Extends<S["ExpertUninstallResult"], ExpertUninstallResult>>;
// @ts-expect-error baseline: FlowReport 与后端 schema 形状不一致
type _FlowReport = Expect<Extends<S["FlowReportRead"], FlowReport>>;
type _FlowReportAction = Expect<Extends<S["FlowReportAction"], FlowReportAction>>;
// @ts-expect-error baseline: FlowReportDestination 与后端 schema 形状不一致
type _FlowReportDestination = Expect<Extends<S["FlowReportDestination"], FlowReportDestination>>;
type _FlowReportLevel = Expect<Extends<S["FlowReportLevel"], FlowReportLevel>>;
type _GitCommit = Expect<Extends<S["GitCommitRead"], GitCommit>>;
type _GitDiff = Expect<Extends<S["GitDiffRead"], GitDiff>>;
// @ts-expect-error baseline: GitFileChange 与后端 schema 形状不一致
type _GitFileChange = Expect<Extends<S["GitFileChangeRead"], GitFileChange>>;
type _GitRepository = Expect<Extends<S["GitRepositoryRead"], GitRepository>>;
// @ts-expect-error baseline: GitRoots 与后端 schema 形状不一致
type _GitRoots = Expect<Extends<S["GitRootsRead"], GitRoots>>;
// @ts-expect-error baseline: GitStatus 与后端 schema 形状不一致
type _GitStatus = Expect<Extends<S["GitStatusRead"], GitStatus>>;
// @ts-expect-error baseline: GuardrailPolicy 与后端 schema 形状不一致
type _GuardrailPolicy = Expect<Extends<S["GuardrailPolicyRead"], GuardrailPolicy>>;
// @ts-expect-error baseline: ImpersonationGrant 与后端 schema 形状不一致
type _ImpersonationGrant = Expect<Extends<S["ImpersonationGrantRead"], ImpersonationGrant>>;
type _IndexJob = Expect<Extends<S["IndexJobRead"], IndexJob>>;
// @ts-expect-error baseline: Invitation 与后端 schema 形状不一致
type _Invitation = Expect<Extends<S["InvitationRead"], Invitation>>;
type _KnowledgeBase = Expect<Extends<S["KnowledgeBaseRead"], KnowledgeBase>>;
type _KnowledgeDocument = Expect<Extends<S["KnowledgeDocumentRead"], KnowledgeDocument>>;
type _KnowledgeDocumentMetadata = Expect<Extends<S["KnowledgeDocumentMetadata"], KnowledgeDocumentMetadata>>;
type _KnowledgeDocumentText = Expect<Extends<S["KnowledgeDocumentTextRead"], KnowledgeDocumentText>>;
type _KnowledgeFolder = Expect<Extends<S["KnowledgeFolderRead"], KnowledgeFolder>>;
type _KnowledgeFolderSyncEntry = Expect<Extends<S["KnowledgeFolderSyncEntry"], KnowledgeFolderSyncEntry>>;
type _KnowledgePassage = Expect<Extends<S["KnowledgePassage"], KnowledgePassage>>;
// @ts-expect-error baseline: KnowledgeSearchDiagnostics 与后端 schema 形状不一致
type _KnowledgeSearchDiagnostics = Expect<Extends<S["KnowledgeSearchDiagnostics"], KnowledgeSearchDiagnostics>>;
type _KnowledgeSearchHit = Expect<Extends<S["KnowledgeSearchHit"], KnowledgeSearchHit>>;
// @ts-expect-error baseline: KnowledgeSearchResponse 与后端 schema 形状不一致
type _KnowledgeSearchResponse = Expect<Extends<S["KnowledgeSearchResponse"], KnowledgeSearchResponse>>;
// @ts-expect-error baseline: MarketPlugin 与后端 schema 形状不一致
type _MarketPlugin = Expect<Extends<S["MarketPluginRead"], MarketPlugin>>;
// @ts-expect-error baseline: McpMarketEntry 与后端 schema 形状不一致
type _McpMarketEntry = Expect<Extends<S["McpMarketEntryRead"], McpMarketEntry>>;
// @ts-expect-error baseline: McpServer 与后端 schema 形状不一致
type _McpServer = Expect<Extends<S["McpServerRead"], McpServer>>;
// @ts-expect-error baseline: McpServerList 与后端 schema 形状不一致
type _McpServerList = Expect<Extends<S["McpServerListRead"], McpServerList>>;
type _Me = Expect<Extends<S["MeRead"], Me>>;
type _Membership = Expect<Extends<S["MembershipRead"], Membership>>;
// @ts-expect-error baseline: Memory 与后端 schema 形状不一致
type _Memory = Expect<Extends<S["MemoryRead"], Memory>>;
type _MemoryCandidate = Expect<Extends<S["MemoryCandidateRead"], MemoryCandidate>>;
// @ts-expect-error baseline: MemoryDetail 与后端 schema 形状不一致
type _MemoryDetail = Expect<Extends<S["MemoryDetailRead"], MemoryDetail>>;
type _MemoryEvidence = Expect<Extends<S["MemoryEvidenceRead"], MemoryEvidence>>;
// @ts-expect-error baseline: MemoryToken 与后端 schema 形状不一致
type _MemoryToken = Expect<Extends<S["MemoryTokenRead"], MemoryToken>>;
// @ts-expect-error baseline: Message 与后端 schema 形状不一致
type _Message = Expect<Extends<S["MessageRead"], Message>>;
type _MessageCitation = Expect<Extends<S["MessageCitation"], MessageCitation>>;
type _ModelCapabilities = Expect<Extends<S["ModelCapabilities"], ModelCapabilities>>;
type _OcrStatus = Expect<Extends<S["OcrStatusRead"], OcrStatus>>;
// @ts-expect-error baseline: Persona 与后端 schema 形状不一致
type _Persona = Expect<Extends<S["PersonaRead"], Persona>>;
// @ts-expect-error baseline: PersonaList 与后端 schema 形状不一致
type _PersonaList = Expect<Extends<S["PersonaListRead"], PersonaList>>;
type _PersonaPreview = Expect<Extends<S["PersonaPreviewRead"], PersonaPreview>>;
// @ts-expect-error baseline: Plugin 与后端 schema 形状不一致
type _Plugin = Expect<Extends<S["PluginRead"], Plugin>>;
// @ts-expect-error baseline: PluginConfig 与后端 schema 形状不一致
type _PluginConfig = Expect<Extends<S["PluginConfigRead"], PluginConfig>>;
// @ts-expect-error baseline: PluginConfigField 与后端 schema 形状不一致
type _PluginConfigField = Expect<Extends<S["PluginConfigFieldRead"], PluginConfigField>>;
// @ts-expect-error baseline: PluginHookBinding 与后端 schema 形状不一致
type _PluginHookBinding = Expect<Extends<S["PluginHookBindingRead"], PluginHookBinding>>;
// @ts-expect-error baseline: PluginHookList 与后端 schema 形状不一致
type _PluginHookList = Expect<Extends<S["PluginHookListRead"], PluginHookList>>;
type _PolicyRule = Expect<Extends<S["PolicyRuleRead"], PolicyRule>>;
// @ts-expect-error baseline: PreferenceRead 与后端 schema 形状不一致
type _PreferenceRead = Expect<Extends<S["PreferenceRead"], PreferenceRead>>;
// @ts-expect-error baseline: Profile 与后端 schema 形状不一致
type _Profile = Expect<Extends<S["ProfileRead"], Profile>>;
// @ts-expect-error baseline: ProviderPreset 与后端 schema 形状不一致
type _ProviderPreset = Expect<Extends<S["ProviderPresetRead"], ProviderPreset>>;
type _QuickPrompt = Expect<Extends<S["QuickPromptRead"], QuickPrompt>>;
// @ts-expect-error baseline: QuotaStatus 与后端 schema 形状不一致
type _QuotaStatus = Expect<Extends<S["QuotaStatusRead"], QuotaStatus>>;
// @ts-expect-error baseline: RetentionPolicies 与后端 schema 形状不一致
type _RetentionPolicies = Expect<Extends<S["RetentionPoliciesRead"], RetentionPolicies>>;
type _RetentionPolicy = Expect<Extends<S["RetentionPolicyRead"], RetentionPolicy>>;
type _Run = Expect<Extends<S["RunRead"], Run>>;
type _RunEvent = Expect<Extends<S["RunEventRead"], RunEvent>>;
// @ts-expect-error baseline: RuntimeSettingItem 与后端 schema 形状不一致
type _RuntimeSettingItem = Expect<Extends<S["RuntimeSettingItem"], RuntimeSettingItem>>;
type _RuntimeSettingsEffective = Expect<Extends<S["RuntimeSettingsEffectiveRead"], RuntimeSettingsEffective>>;
// @ts-expect-error baseline: RuntimeSettingsRead 与后端 schema 形状不一致
type _RuntimeSettingsRead = Expect<Extends<S["RuntimeSettingsRead"], RuntimeSettingsRead>>;
type _Secret = Expect<Extends<S["SecretRead"], Secret>>;
type _SemanticCacheStats = Expect<Extends<S["SemanticCacheStatsRead"], SemanticCacheStats>>;
// @ts-expect-error baseline: SendMessageResponse 与后端 schema 形状不一致
type _SendMessageResponse = Expect<Extends<S["SendMessageResponse"], SendMessageResponse>>;
type _Skill = Expect<Extends<S["SkillRead"], Skill>>;
// @ts-expect-error baseline: SkillHubEntry 与后端 schema 形状不一致
type _SkillHubEntry = Expect<Extends<S["SkillHubEntryRead"], SkillHubEntry>>;
// @ts-expect-error baseline: SkillPackage 与后端 schema 形状不一致
type _SkillPackage = Expect<Extends<S["SkillPackageRead"], SkillPackage>>;
// @ts-expect-error baseline: SlashExecuteResult 与后端 schema 形状不一致
type _SlashExecuteResult = Expect<Extends<S["SlashExecuteResult"], SlashExecuteResult>>;
type _Team = Expect<Extends<S["TeamRead"], Team>>;
type _TeamMember = Expect<Extends<S["TeamMemberRead"], TeamMember>>;
type _Tenant = Expect<Extends<S["TenantRead"], Tenant>>;
type _TerminalSession = Expect<Extends<S["TerminalSessionRead"], TerminalSession>>;
// @ts-expect-error baseline: TerminalSessionCommand 与后端 schema 形状不一致
type _TerminalSessionCommand = Expect<Extends<S["TerminalSessionCommand"], TerminalSessionCommand>>;
type _TerminalSessionFile = Expect<Extends<S["TerminalSessionFile"], TerminalSessionFile>>;
type _Tool = Expect<Extends<S["ToolRead"], Tool>>;
type _UsageBucket = Expect<Extends<S["UsageBucketRead"], UsageBucket>>;
type _UsageOverview = Expect<Extends<S["UsageOverviewRead"], UsageOverview>>;
// @ts-expect-error baseline: WorkflowDefinition 与后端 schema 形状不一致
type _WorkflowDefinition = Expect<Extends<S["WorkflowDefinitionRead"], WorkflowDefinition>>;
// @ts-expect-error baseline: WorkflowExecutionDetail 与后端 schema 形状不一致
type _WorkflowExecutionDetail = Expect<Extends<S["WorkflowExecutionDetailRead"], WorkflowExecutionDetail>>;
