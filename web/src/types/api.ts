// Shapes of API payloads consumed by the UI. Dates are `Date` where the server-side code produced them.
/* eslint-disable */

export type SessionActivityEvent = { canOpen: boolean; type: "session_started" | "session_ended"; companyUuid: string; sessionUuid: string; activityUuid: string; directIdeaUuid: null | string; agentUuid: string; originConnectionUuid: null | string };

export type TranscriptEvent = { companyUuid: string; sessionUuid: string; trigger: "turn_created" | "turn_status_changed" | "transcript_appended"; turn: TurnView; messages: TranscriptMessageView[] };

export type ExecutionEvent = { companyUuid: string; connectionUuid: string; executions: ExecutionView[] };

export type SessionResponse = { uuid: string; agentUuid: string; name: string; description: null | string; status: string; lastActiveAt: string; createdAt: string; updatedAt: string; checkins: SessionCheckinInfo[] };

export type CommentWithOwner = { author: CommentAuthor; uuid: string; targetType: string; targetUuid: string; content: string; createdAt: string; updatedAt: string; reviewDispatch?: null | { turnUuid: null | string; sessionId: null | string } };

export type ReferenceArtifactResponse = { uuid: string; targetType: string; targetUuid: string; type: string; url: string; title: string; notes: null | string; createdBy: null | { type: string; uuid: string; name: string }; createdAt: string; updatedAt: string };

export type TaskSessionInfo = { sessionUuid: string; sessionName: string; agentUuid: string; agentName: string; checkinAt: string };

export type ListTasksResult = { tasks: TaskResponse[]; total: number };

export type ActivityResponse = { uuid: string; targetType: string; targetUuid: string; action: string; actorType: string; actorName: string; actorUuid: string; actorAvatarSeed?: null | string; value: unknown; sessionUuid?: null | string; sessionName?: null | string; createdAt: string };

export type GetProjectTaskDependenciesResult = { nodes: ({ uuid: string; title: string; status: string; priority: string; proposalUuid: null | string })[]; edges: { from: string; to: string }[] };

export type ResolvedProjectAgentCwdTarget = { actorUserUuid: string; source: "project_fixed" | "temporary" | "registered_instance" | "unconfigured"; agentUuid: string; host: null | string; cwd: null | string; availability: "ready" | "offline" | "invalid"; promptPolicy: "suppress" | "none" | "select"; connectionUuid: null | string; agentInstanceUuid: null | string };

export type GetTaskDependenciesResult = { dependsOn: TaskDependencyInfo[]; dependedBy: TaskDependencyInfo[] };

export type GetAssignableAgentsResult = ({ uuid: string; name: string; roles: string[]; ownerUuid: null | string })[];

export type GetCompanyUsersResult = ({ uuid: string; name: null | string; email: null | string; avatarSeed: string })[];

export type ResourceGraphNodeType = "idea" | "document" | "task" | "proposal";

export type ResourceGraphEdgeKind = "derive" | "lineage" | "depends";

export type ResourceGraphResult = { nodes: ResourceGraphNode[]; edges: ResourceGraphEdge[] };

export type IdeaResponse = { uuid: string; title: string; content: null | string; attachments: unknown; status: string; assignee: null | { type: string; uuid: string; name: string; avatarSeed?: null | string; assignedAt: null | string; assignedBy: null | { type: string; uuid: string; name: string; avatarSeed?: null | string }; instance?: { agentUuid: string; host: string; cwd: null | string } }; project?: { uuid: string; name: string }; elaborationStatus?: string; elaborationDepth?: string; createdBy: null | { type: string; uuid: string; name: string; avatarSeed?: null | string }; createdAt: string; updatedAt: string; reportCount?: number; reports?: DocumentResponse[]; isContainer: boolean; parentUuid?: null | string; parent?: null | IdeaLineageParent; children?: IdeaLineageChild[]; childCount?: number; descendantUuids?: string[] };

export type GetIdeaWithDerivedStatusResult = null | IdeaResponse & DerivedStatusResult & { childProgress?: null | ChildProgress };

export type BlockedAssignee = { assigneeType: string; assigneeUuid: string; name: null | string; entities: BlockedAssigneeEntity[] };

export type GetProposalsByIdeaUuidResult = ProposalResponse[];

export type ListDocumentsByProposalUuidsResult = DocumentResponse[];

export type GetTaskResult = null | TaskResponse;

export type ListProjectsResult = { projects: ({ uuid: string; createdAt: Date; updatedAt: Date; name: string; _count: { ideas: number; documents: number; tasks: number; proposals: number }; description: null | string; groupUuid: null | string })[]; total: number };

export type ListProjectGroupsResult = { groups: ProjectGroupResponse[]; total: number; ungroupedCount: number };

export type BadgeHint = null | "open" | "researching" | "answer_questions" | "planning" | "review_proposal" | "building" | "verify_work" | "done";

export type TrackerGroupsResult = { groups: { [key: string]: TrackerIdeaItem[] }; counts: { [key: string]: number } };

export type TrackerIdeaItem = { uuid: string; title: string; status: string; derivedStatus: "done" | "todo" | "in_progress" | "human_conduct_required"; badgeHint: null | "open" | "researching" | "answer_questions" | "planning" | "review_proposal" | "building" | "verify_work" | "done"; createdAt: string; parentUuid: null | string; childCount: number; isContainer: boolean; childProgress?: null | ChildProgress; referenceCount: number };

export type GetProjectStatsResult = { ideas: { total: number; open: number }; tasks: { total: number; inProgress: number; todo: number; toVerify: number; done: number }; proposals: { total: number; pending: number }; documents: { total: number } };

export type GetTrackerGroupsResult = TrackerGroupsResult;

export type SessionView = { uuid: string; agentUuid: string; sessionId: string; backendSessionId: null | string; directIdeaUuid: null | string; originConnectionUuid: null | string; runtimeCwd?: null | string; cli: null | CliSessionView; originBound: boolean; continuable: boolean; status: string; title: null | string; lastTurnAt: string; totalInputTokens: number; totalOutputTokens: number; totalCacheReadTokens: number; totalCacheCreationTokens: number; createdAt: string; updatedAt: string };

export type ListDocumentsResult = { documents: DocumentResponse[]; total: number };

export type GetDocumentResult = null | DocumentResponse;

export type GetResearchEligibilityResult = { eligible: true } | { eligible: false; reason: "development_started" | "idea_completed" | "idea_not_found" };

export type ResearchErrorCode = "unknown" | "development_started" | "idea_completed" | "idea_not_found" | "unauthorized" | "assignment_required" | "permission_denied" | "agent_offline" | "origin_conflict" | "target_changed";

export type DocumentDraft = { uuid: string; type: string; title: string; content: string };

export type TaskDraft = { uuid: string; title: string; description?: string; storyPoints?: number; priority?: string; acceptanceCriteria?: string; acceptanceCriteriaItems?: AcceptanceCriteriaItem[]; dependsOnDraftUuids?: string[]; kind?: "other" | "implementation" | "verification" | "docs" };

export type DocumentDraftInput = { content: string; title: string; type: string } & { uuid?: string };

export type TaskDraftInput = { description?: string; title: string; priority?: string; storyPoints?: number; acceptanceCriteria?: string; acceptanceCriteriaItems?: AcceptanceCriteriaItem[]; dependsOnDraftUuids?: string[]; kind?: "other" | "implementation" | "verification" | "docs" } & { uuid?: string };

export type ListProposalsResult = { proposals: ProposalResponse[]; total: number };

export type ValidationIssue = { id: string; level: "info" | "error" | "warning"; message: string; field?: string; params?: { [key: string]: string } };

export type ValidationResult = { valid: boolean; issues: ValidationIssue[] };

export type GetProposalResult = null | ProposalResponse;

export type GetMaterializedEntitiesResult = { tasks: { uuid: string; status: string; title: string }[]; documents: { uuid: string; title: string }[] };

export type GetIdeaResult = null | IdeaResponse;

export type ListIdeasResult = { ideas: IdeaResponse[]; total: number };

export type AgentSessionIndexEntry = { agentUuid: string; lastTurnAt: string; sessionCount: number };

export type SessionDetailView = { session: SessionView; turns: TurnWithMessagesView[]; hasMore: boolean; oldestTurnSeq: null | number; oldestMsgSeq: null | number };

export type TranscriptMessageView = { uuid: string; turnUuid: string; role: string; text: string; seq: number; createdAt: string };

export type TurnWithMessagesView = { messages: TranscriptMessageView[]; uuid: string; sessionUuid: string; backendSessionId: null | string; seq: number; trigger: string; promptText: null | string; operationPayload?: unknown; status: string; interruptedReason: null | string; relayError: null | string; wakeError?: null | { kind: "startup" | "execution" | "protocol"; source: "claude" | "codex" | "trae" | "pi" | "kiro" | "dsh" | "openclaw" | "hermes"; message: string; details: null | string; exitCode: null | number; signal: null | string }; usage: null | TokenUsage; executionUuid: null | string; startedAt: null | string; endedAt: null | string; createdAt: string };

export type ExecutionView = { uuid: string; agentUuid: string; connectionUuid: string; entityType: string; entityUuid: string; sessionId?: string; rootIdeaUuid: null | string; directIdeaUuid: null | string; status: string; interruptedReason: null | string; startedAt: null | string; createdAt: string; updatedAt: string; entityTitle: null | string; projectUuid: null | string; rootIdeaTitle: null | string };

export type TokenUsage = { inputTokens: null | number; outputTokens: null | number; cacheCreationTokens: null | number; cacheReadTokens: null | number; model: null | string; source: string };

export type ProjectVisibility = "public" | "private";

export type ResourceGraphNode = { uuid: string; type: "idea" | "document" | "task" | "proposal"; title: string; status: string; parentIdeaUuid?: null | string; proposalUuid?: null | string; ideaUuid?: null | string; sourceIdeaUuids?: string[] };

export type ResourceGraphEdge = { from: string; to: string; kind: "derive" | "lineage" | "depends" };

export type OrchestratorAttribution = { type: "user" | "agent"; uuid: string; name: string; avatarSeed?: null | string } & { type: "agent" };

export type MoveIdeaResult = MoveIdeaResponse;

export type SetIdeaParentResult = IdeaResponse;

export type TurnView = { uuid: string; sessionUuid: string; backendSessionId: null | string; seq: number; trigger: string; promptText: null | string; operationPayload?: unknown; status: string; interruptedReason: null | string; relayError: null | string; wakeError?: null | { kind: "startup" | "execution" | "protocol"; source: "claude" | "codex" | "trae" | "pi" | "kiro" | "dsh" | "openclaw" | "hermes"; message: string; details: null | string; exitCode: null | number; signal: null | string }; usage: null | TokenUsage; executionUuid: null | string; startedAt: null | string; endedAt: null | string; createdAt: string };

export type SessionCheckinInfo = { taskUuid: string; checkinAt: string; checkoutAt: null | string };

export type CommentAuthor = { type: string; uuid: string; name: string; avatarSeed?: null | string; owner?: { uuid: string; name: string } };

export type TaskResponse = { uuid: string; title: string; description: null | string; status: string; priority: string; storyPoints: null | number; acceptanceCriteria: null | string; acceptanceCriteriaItems: AcceptanceCriterionResponse[]; acceptanceStatus: string; acceptanceSummary: AcceptanceSummary; assignee: null | { type: string; uuid: string; name: string; avatarSeed?: null | string; assignedAt: null | string; assignedBy: null | { type: string; uuid: string; name: string; avatarSeed?: null | string }; instance?: { agentUuid: string; host: string; cwd: null | string } }; proposalUuid: null | string; ideaUuid: null | string; project?: { uuid: string; name: string }; createdBy: null | { type: string; uuid: string; name: string; avatarSeed?: null | string }; dependsOn: TaskDependencyInfo[]; dependedBy: TaskDependencyInfo[]; commentCount: number; createdAt: string; updatedAt: string };

export type TaskDependencyInfo = { uuid: string; title: string; status: string };

export type DocumentResponse = { uuid: string; type: string; title: string; content?: null | string; version: number; proposalUuid: null | string; project?: { uuid: string; name: string }; createdBy: null | { type: string; uuid: string; name: string }; createdAt: string; updatedAt: string };

export type IdeaLineageParent = { uuid: string; title: string; status: string };

export type IdeaLineageChild = { uuid: string; title: string; status: string; derivedStatus: "done" | "todo" | "in_progress" | "human_conduct_required" };

export type DerivedStatusResult = { derivedStatus: "done" | "todo" | "in_progress" | "human_conduct_required"; badgeHint: null | "open" | "researching" | "answer_questions" | "planning" | "review_proposal" | "building" | "verify_work" | "done" };

export type ChildProgress = { done: number; total: number };

export type BlockedAssigneeEntity = { type: "idea" | "task"; uuid: string; title: string };

export type ProposalResponse = { uuid: string; title: string; description: null | string; inputType: string; inputUuids: string[]; documentDrafts: null | DocumentDraft[]; taskDrafts: null | TaskDraft[]; status: string; project?: { uuid: string; name: string }; createdBy: null | { type: string; uuid: string; name: string; avatarSeed?: null | string }; createdByType: string; review: null | { reviewedBy: { type: string; uuid: string; name: string; avatarSeed?: null | string }; reviewNote: null | string; reviewedAt: null | string }; createdAt: string; updatedAt: string };

export type ProjectGroupResponse = { uuid: string; name: string; description: null | string; projectCount: number; visibility: string; accessLevel: string; explicitRole: null | "admin" | "viewer" | "editor"; canManage: boolean; canCreateProject: boolean; accessInitialized: boolean; implicitAdmin: boolean; createdAt: string; updatedAt: string };

export type CliSessionView = { leased: boolean; host: null | string; cwd: null | string };

export type AcceptanceCriteriaItem = { description: string; required?: boolean };

export type MoveIdeaResponse = { moved: MoveIdeaCounts; uuid: string; title: string; content: null | string; attachments: unknown; status: string; assignee: null | { type: string; uuid: string; name: string; avatarSeed?: null | string; assignedAt: null | string; assignedBy: null | { type: string; uuid: string; name: string; avatarSeed?: null | string }; instance?: { agentUuid: string; host: string; cwd: null | string } }; project?: { uuid: string; name: string }; elaborationStatus?: string; elaborationDepth?: string; createdBy: null | { type: string; uuid: string; name: string; avatarSeed?: null | string }; createdAt: string; updatedAt: string; reportCount?: number; reports?: DocumentResponse[]; isContainer: boolean; parentUuid?: null | string; parent?: null | IdeaLineageParent; children?: IdeaLineageChild[]; childCount?: number; descendantUuids?: string[] };

export type AcceptanceCriterionResponse = { uuid: string; description: string; required: boolean; devStatus: string; devEvidence: null | string; devMarkedByType: null | string; devMarkedBy: null | string; devMarkedAt: null | string; status: string; evidence: null | string; markedByType: null | string; markedBy: null | string; markedAt: null | string; sortOrder: number };

export type AcceptanceSummary = { total: number; required: number; passed: number; failed: number; pending: number; requiredPassed: number; requiredFailed: number; requiredPending: number };

export type MoveIdeaCounts = { ideas: number; proposals: number; documents: number; tasks: number; activities: number };

/** Agent presence signal delivered over the realtime stream. */
export interface PresenceEvent {
  companyUuid: string;
  projectUuid: string;
  entityType: "task" | "idea" | "proposal" | "document";
  entityUuid: string;
  /** Optional sub-entity for nested resources (e.g., draft within a proposal) */
  subEntityType?: string;
  subEntityUuid?: string;
  agentUuid: string;
  agentName: string;
  action: "view" | "mutate";
  timestamp: number;
}
