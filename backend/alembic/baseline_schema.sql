--
-- PostgreSQL database dump
--


-- Dumped from database version 17.12
-- Dumped by pg_dump version 17.12

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: AcceptanceCriterion; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."AcceptanceCriterion" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "taskUuid" text NOT NULL,
    description text NOT NULL,
    required boolean DEFAULT true NOT NULL,
    "devStatus" text DEFAULT 'pending'::text NOT NULL,
    "devEvidence" text,
    "devMarkedByType" text,
    "devMarkedBy" text,
    "devMarkedAt" timestamp(3) without time zone,
    status text DEFAULT 'pending'::text NOT NULL,
    evidence text,
    "markedByType" text,
    "markedBy" text,
    "markedAt" timestamp(3) without time zone,
    "sortOrder" integer DEFAULT 0 NOT NULL,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL
);


--
-- Name: AcceptanceCriterion_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."AcceptanceCriterion_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: AcceptanceCriterion_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."AcceptanceCriterion_id_seq" OWNED BY public."AcceptanceCriterion".id;


--
-- Name: Activity; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Activity" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "actorType" text NOT NULL,
    action text NOT NULL,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "actorUuid" text NOT NULL,
    "companyUuid" text NOT NULL,
    "projectUuid" text NOT NULL,
    "targetType" text NOT NULL,
    "targetUuid" text NOT NULL,
    value jsonb,
    "sessionName" text,
    "sessionUuid" text
);


--
-- Name: Activity_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Activity_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Activity_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Activity_id_seq" OWNED BY public."Activity".id;


--
-- Name: Agent; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Agent" (
    id integer NOT NULL,
    uuid text NOT NULL,
    name text NOT NULL,
    roles text[] DEFAULT ARRAY['developer'::text],
    "lastActiveAt" timestamp(3) without time zone,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "companyUuid" text NOT NULL,
    "ownerUuid" text,
    persona text,
    "systemPrompt" text,
    permissions text[] DEFAULT ARRAY[]::text[]
);


--
-- Name: AgentInstance; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."AgentInstance" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "agentUuid" text NOT NULL,
    host text DEFAULT ''::text NOT NULL,
    cwd text,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL
);


--
-- Name: AgentInstance_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."AgentInstance_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: AgentInstance_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."AgentInstance_id_seq" OWNED BY public."AgentInstance".id;


--
-- Name: AgentSession; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."AgentSession" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "agentUuid" text NOT NULL,
    name text NOT NULL,
    description text,
    status text DEFAULT 'active'::text NOT NULL,
    "lastActiveAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL
);


--
-- Name: AgentSession_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."AgentSession_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: AgentSession_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."AgentSession_id_seq" OWNED BY public."AgentSession".id;


--
-- Name: AgentTeam; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."AgentTeam" (
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "ownerUuid" text NOT NULL,
    name text NOT NULL,
    description text DEFAULT ''::text NOT NULL,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL
);


--
-- Name: AgentTeamMember; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."AgentTeamMember" (
    uuid text NOT NULL,
    "teamUuid" text NOT NULL,
    "agentUuid" text NOT NULL,
    role text NOT NULL
);


--
-- Name: Agent_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Agent_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Agent_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Agent_id_seq" OWNED BY public."Agent".id;


--
-- Name: ApiKey; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."ApiKey" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "keyHash" text NOT NULL,
    "keyPrefix" text NOT NULL,
    name text,
    "lastUsed" timestamp(3) without time zone,
    "expiresAt" timestamp(3) without time zone,
    "revokedAt" timestamp(3) without time zone,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "agentUuid" text NOT NULL,
    "companyUuid" text NOT NULL
);


--
-- Name: ApiKey_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."ApiKey_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ApiKey_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."ApiKey_id_seq" OWNED BY public."ApiKey".id;


--
-- Name: Comment; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Comment" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "targetType" text NOT NULL,
    content text NOT NULL,
    "authorType" text NOT NULL,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    "authorUuid" text NOT NULL,
    "companyUuid" text NOT NULL,
    "targetUuid" text NOT NULL
);


--
-- Name: Comment_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Comment_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Comment_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Comment_id_seq" OWNED BY public."Comment".id;


--
-- Name: Company; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Company" (
    id integer NOT NULL,
    uuid text NOT NULL,
    name text NOT NULL,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "emailDomains" text[] DEFAULT ARRAY[]::text[],
    "oidcClientId" text,
    "oidcEnabled" boolean DEFAULT false NOT NULL,
    "oidcIssuer" text,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    "localAuthEnabled" boolean DEFAULT false NOT NULL
);


--
-- Name: Company_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Company_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Company_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Company_id_seq" OWNED BY public."Company".id;


--
-- Name: DaemonConnection; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."DaemonConnection" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "agentUuid" text NOT NULL,
    "clientType" text NOT NULL,
    "clientVersion" text,
    host text DEFAULT ''::text NOT NULL,
    "startedAt" timestamp(3) without time zone,
    status text DEFAULT 'online'::text NOT NULL,
    "connectedAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "lastSeenAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "disconnectedAt" timestamp(3) without time zone,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    cwd text,
    "agentInstanceUuid" text
);


--
-- Name: DaemonConnection_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."DaemonConnection_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: DaemonConnection_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."DaemonConnection_id_seq" OWNED BY public."DaemonConnection".id;


--
-- Name: DaemonDirectoryRequest; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."DaemonDirectoryRequest" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "callerUserUuid" text NOT NULL,
    "agentUuid" text NOT NULL,
    "targetConnectionUuid" text NOT NULL,
    operation text NOT NULL,
    prefix text,
    cwd text,
    cursor text,
    "limit" integer NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    result jsonb,
    "errorCode" text,
    "deadlineAt" timestamp(3) without time zone NOT NULL,
    "completedAt" timestamp(3) without time zone,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL
);


--
-- Name: DaemonDirectoryRequest_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."DaemonDirectoryRequest_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: DaemonDirectoryRequest_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."DaemonDirectoryRequest_id_seq" OWNED BY public."DaemonDirectoryRequest".id;


--
-- Name: DaemonExecution; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."DaemonExecution" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "agentUuid" text NOT NULL,
    "connectionUuid" text NOT NULL,
    "entityType" text NOT NULL,
    "entityUuid" text NOT NULL,
    "rootIdeaUuid" text,
    status text NOT NULL,
    "startedAt" timestamp(3) without time zone,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    "interruptedReason" text,
    "directIdeaUuid" text,
    "sessionId" text DEFAULT ''::text NOT NULL
);


--
-- Name: DaemonExecution_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."DaemonExecution_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: DaemonExecution_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."DaemonExecution_id_seq" OWNED BY public."DaemonExecution".id;


--
-- Name: DaemonSession; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."DaemonSession" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "agentUuid" text NOT NULL,
    "sessionId" text NOT NULL,
    "directIdeaUuid" text,
    "originConnectionUuid" text,
    status text DEFAULT 'active'::text NOT NULL,
    title text,
    "lastTurnAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    "totalInputTokens" integer DEFAULT 0 NOT NULL,
    "totalOutputTokens" integer DEFAULT 0 NOT NULL,
    "totalCacheCreationTokens" integer DEFAULT 0 NOT NULL,
    "totalCacheReadTokens" integer DEFAULT 0 NOT NULL,
    "backendSessionId" text,
    "runtimeCwd" text,
    "cliLeaseHolder" text,
    "cliLeaseExpiresAt" timestamp(3) without time zone,
    "cliHost" text,
    "cliCwd" text,
    continuable boolean DEFAULT true NOT NULL
);


--
-- Name: DaemonSessionTurn; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."DaemonSessionTurn" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "sessionUuid" text NOT NULL,
    seq integer NOT NULL,
    trigger text NOT NULL,
    "promptText" text,
    status text DEFAULT 'pending'::text NOT NULL,
    "executionUuid" text,
    "startedAt" timestamp(3) without time zone,
    "endedAt" timestamp(3) without time zone,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "interruptedReason" text,
    "relayError" text,
    usage jsonb,
    "backendSessionId" text,
    "operationPayload" jsonb,
    "wakeError" jsonb,
    "wakeContext" jsonb,
    "admissionUuid" text,
    "admissionConnectionUuid" text,
    "admissionTurnUuids" jsonb,
    "wakeNotificationUuid" text,
    "wakeTargetConnectionUuid" text,
    "wakeRuntimeCwd" text,
    "drainedAt" timestamp(3) without time zone
);


--
-- Name: DaemonSessionTurn_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."DaemonSessionTurn_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: DaemonSessionTurn_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."DaemonSessionTurn_id_seq" OWNED BY public."DaemonSessionTurn".id;


--
-- Name: DaemonSession_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."DaemonSession_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: DaemonSession_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."DaemonSession_id_seq" OWNED BY public."DaemonSession".id;


--
-- Name: DaemonTranscriptMessage; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."DaemonTranscriptMessage" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "turnUuid" text NOT NULL,
    role text NOT NULL,
    text text NOT NULL,
    seq integer NOT NULL,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: DaemonTranscriptMessage_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."DaemonTranscriptMessage_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: DaemonTranscriptMessage_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."DaemonTranscriptMessage_id_seq" OWNED BY public."DaemonTranscriptMessage".id;


--
-- Name: Document; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Document" (
    id integer NOT NULL,
    uuid text NOT NULL,
    type text NOT NULL,
    title text NOT NULL,
    content text,
    version integer DEFAULT 1 NOT NULL,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    "companyUuid" text NOT NULL,
    "createdByUuid" text NOT NULL,
    "projectUuid" text NOT NULL,
    "proposalUuid" text
);


--
-- Name: Document_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Document_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Document_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Document_id_seq" OWNED BY public."Document".id;


--
-- Name: ElaborationQuestion; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."ElaborationQuestion" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "roundUuid" text NOT NULL,
    "questionId" text NOT NULL,
    text text NOT NULL,
    category text NOT NULL,
    options jsonb NOT NULL,
    required boolean DEFAULT true NOT NULL,
    "selectedOptionId" text,
    "customText" text,
    "answeredAt" timestamp(3) without time zone,
    "answeredByType" text,
    "answeredByUuid" text,
    "issueType" text,
    "issueDescription" text
);


--
-- Name: ElaborationQuestion_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."ElaborationQuestion_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ElaborationQuestion_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."ElaborationQuestion_id_seq" OWNED BY public."ElaborationQuestion".id;


--
-- Name: ElaborationRound; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."ElaborationRound" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "ideaUuid" text NOT NULL,
    "roundNumber" integer NOT NULL,
    status text DEFAULT 'pending_answers'::text NOT NULL,
    "createdByType" text NOT NULL,
    "createdByUuid" text NOT NULL,
    "validatedAt" timestamp(3) without time zone,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    "isAppended" boolean DEFAULT false NOT NULL
);


--
-- Name: ElaborationRound_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."ElaborationRound_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ElaborationRound_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."ElaborationRound_id_seq" OWNED BY public."ElaborationRound".id;


--
-- Name: Idea; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Idea" (
    id integer NOT NULL,
    uuid text NOT NULL,
    title text NOT NULL,
    content text,
    attachments jsonb,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    "assignedAt" timestamp(3) without time zone,
    "assigneeType" text,
    status text DEFAULT 'open'::text NOT NULL,
    "assignedByUuid" text,
    "assigneeUuid" text,
    "companyUuid" text NOT NULL,
    "createdByUuid" text NOT NULL,
    "projectUuid" text NOT NULL,
    "elaborationDepth" text,
    "elaborationStatus" text,
    "parentUuid" text,
    "isContainer" boolean DEFAULT false NOT NULL,
    "cwdSource" text,
    "cwdHost" text,
    "runtimeCwd" text,
    "assignedByType" text
);


--
-- Name: Idea_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Idea_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Idea_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Idea_id_seq" OWNED BY public."Idea".id;


--
-- Name: LocalUserAudit; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."LocalUserAudit" (
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "actorType" text NOT NULL,
    "actorUuid" text NOT NULL,
    "targetUuid" text NOT NULL,
    action text NOT NULL,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: Mention; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Mention" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "sourceType" text NOT NULL,
    "sourceUuid" text NOT NULL,
    "mentionedType" text NOT NULL,
    "mentionedUuid" text NOT NULL,
    "actorType" text NOT NULL,
    "actorUuid" text NOT NULL,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: Mention_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Mention_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Mention_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Mention_id_seq" OWNED BY public."Mention".id;


--
-- Name: Notification; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Notification" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "projectUuid" text NOT NULL,
    "recipientType" text NOT NULL,
    "recipientUuid" text NOT NULL,
    "entityType" text NOT NULL,
    "entityUuid" text NOT NULL,
    "entityTitle" text NOT NULL,
    "projectName" text NOT NULL,
    action text NOT NULL,
    message text NOT NULL,
    "actorType" text NOT NULL,
    "actorUuid" text NOT NULL,
    "actorName" text NOT NULL,
    "readAt" timestamp(3) without time zone,
    "archivedAt" timestamp(3) without time zone,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    "instructionText" text
);


--
-- Name: NotificationPreference; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."NotificationPreference" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "ownerType" text NOT NULL,
    "ownerUuid" text NOT NULL,
    "taskAssigned" boolean DEFAULT true NOT NULL,
    "taskStatusChanged" boolean DEFAULT true NOT NULL,
    "taskVerified" boolean DEFAULT true NOT NULL,
    "taskReopened" boolean DEFAULT true NOT NULL,
    "proposalSubmitted" boolean DEFAULT true NOT NULL,
    "proposalApproved" boolean DEFAULT true NOT NULL,
    "proposalRejected" boolean DEFAULT true NOT NULL,
    "ideaClaimed" boolean DEFAULT true NOT NULL,
    "commentAdded" boolean DEFAULT true NOT NULL,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    "elaborationAnswered" boolean DEFAULT true NOT NULL,
    "elaborationRequested" boolean DEFAULT true NOT NULL,
    mentioned boolean DEFAULT true NOT NULL
);


--
-- Name: NotificationPreference_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."NotificationPreference_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: NotificationPreference_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."NotificationPreference_id_seq" OWNED BY public."NotificationPreference".id;


--
-- Name: Notification_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Notification_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Notification_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Notification_id_seq" OWNED BY public."Notification".id;


--
-- Name: Project; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Project" (
    id integer NOT NULL,
    uuid text NOT NULL,
    name text NOT NULL,
    description text,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    "companyUuid" text NOT NULL,
    "groupUuid" text,
    "createdByUuid" text,
    visibility text DEFAULT 'public'::text NOT NULL
);


--
-- Name: ProjectAgentCwdPreference; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."ProjectAgentCwdPreference" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "userUuid" text NOT NULL,
    "projectUuid" text NOT NULL,
    "agentUuid" text NOT NULL,
    host text NOT NULL,
    cwd text NOT NULL,
    "anchorAgentInstanceUuid" text,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL
);


--
-- Name: ProjectAgentCwdPreference_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."ProjectAgentCwdPreference_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ProjectAgentCwdPreference_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."ProjectAgentCwdPreference_id_seq" OWNED BY public."ProjectAgentCwdPreference".id;


--
-- Name: ProjectAgentTeam; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."ProjectAgentTeam" (
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "projectUuid" text NOT NULL,
    "ownerUuid" text NOT NULL,
    "templateUuid" text,
    "templateName" text NOT NULL,
    overrides jsonb DEFAULT '{}'::jsonb NOT NULL,
    snapshot jsonb DEFAULT '{}'::jsonb NOT NULL,
    revision integer DEFAULT 1 NOT NULL,
    "lastLeadAgentUuid" text,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL
);


--
-- Name: ProjectGroup; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."ProjectGroup" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    name text NOT NULL,
    description text DEFAULT ''::text,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    visibility text DEFAULT 'public'::text NOT NULL,
    "createdByUuid" text,
    "accessVersion" integer DEFAULT 0 NOT NULL,
    CONSTRAINT "ProjectGroup_visibility_check" CHECK ((visibility = ANY (ARRAY['public'::text, 'private'::text])))
);


--
-- Name: ProjectGroupMember; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."ProjectGroupMember" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "groupUuid" text NOT NULL,
    "userUuid" text NOT NULL,
    role text NOT NULL,
    "addedByUuid" text,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    CONSTRAINT "ProjectGroupMember_role_check" CHECK ((role = ANY (ARRAY['viewer'::text, 'editor'::text, 'admin'::text])))
);


--
-- Name: ProjectGroupMember_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."ProjectGroupMember_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ProjectGroupMember_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."ProjectGroupMember_id_seq" OWNED BY public."ProjectGroupMember".id;


--
-- Name: ProjectGroup_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."ProjectGroup_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ProjectGroup_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."ProjectGroup_id_seq" OWNED BY public."ProjectGroup".id;


--
-- Name: ProjectMember; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."ProjectMember" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "projectUuid" text NOT NULL,
    "userUuid" text NOT NULL,
    role text NOT NULL,
    "addedByUuid" text,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL
);


--
-- Name: ProjectMember_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."ProjectMember_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ProjectMember_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."ProjectMember_id_seq" OWNED BY public."ProjectMember".id;


--
-- Name: ProjectVisit; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."ProjectVisit" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "userUuid" text NOT NULL,
    "projectUuid" text NOT NULL,
    "lastVisitedAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "pinnedAt" timestamp(3) without time zone,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL
);


--
-- Name: ProjectVisit_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."ProjectVisit_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ProjectVisit_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."ProjectVisit_id_seq" OWNED BY public."ProjectVisit".id;


--
-- Name: Project_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Project_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Project_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Project_id_seq" OWNED BY public."Project".id;


--
-- Name: Proposal; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Proposal" (
    id integer NOT NULL,
    uuid text NOT NULL,
    title text NOT NULL,
    description text,
    "inputType" text NOT NULL,
    status text DEFAULT 'draft'::text NOT NULL,
    "reviewNote" text,
    "reviewedAt" timestamp(3) without time zone,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    "companyUuid" text NOT NULL,
    "createdByUuid" text NOT NULL,
    "inputUuids" jsonb NOT NULL,
    "projectUuid" text NOT NULL,
    "reviewedByUuid" text,
    "createdByType" text DEFAULT 'agent'::text NOT NULL,
    "documentDrafts" jsonb,
    "taskDrafts" jsonb
);


--
-- Name: Proposal_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Proposal_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Proposal_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Proposal_id_seq" OWNED BY public."Proposal".id;


--
-- Name: ReferenceArtifact; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."ReferenceArtifact" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "targetType" text NOT NULL,
    "targetUuid" text NOT NULL,
    type text NOT NULL,
    url text NOT NULL,
    title text NOT NULL,
    notes text,
    "createdByType" text NOT NULL,
    "createdByUuid" text NOT NULL,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL
);


--
-- Name: ReferenceArtifact_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."ReferenceArtifact_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ReferenceArtifact_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."ReferenceArtifact_id_seq" OWNED BY public."ReferenceArtifact".id;


--
-- Name: SessionTaskCheckin; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."SessionTaskCheckin" (
    id integer NOT NULL,
    "sessionUuid" text NOT NULL,
    "taskUuid" text NOT NULL,
    "checkinAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "checkoutAt" timestamp(3) without time zone
);


--
-- Name: SessionTaskCheckin_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."SessionTaskCheckin_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: SessionTaskCheckin_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."SessionTaskCheckin_id_seq" OWNED BY public."SessionTaskCheckin".id;


--
-- Name: Task; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Task" (
    id integer NOT NULL,
    uuid text NOT NULL,
    title text NOT NULL,
    description text,
    status text DEFAULT 'open'::text NOT NULL,
    priority text DEFAULT 'medium'::text NOT NULL,
    "assigneeType" text,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "updatedAt" timestamp(3) without time zone NOT NULL,
    "assignedAt" timestamp(3) without time zone,
    "assignedByUuid" text,
    "assigneeUuid" text,
    "companyUuid" text NOT NULL,
    "createdByUuid" text NOT NULL,
    "projectUuid" text NOT NULL,
    "proposalUuid" text,
    "storyPoints" double precision,
    "acceptanceCriteria" text,
    "cwdSource" text,
    "cwdHost" text,
    "runtimeCwd" text,
    "assignedByType" text,
    "ideaUuid" text
);


--
-- Name: TaskDependency; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."TaskDependency" (
    id integer NOT NULL,
    "taskUuid" text NOT NULL,
    "dependsOnUuid" text NOT NULL,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: TaskDependency_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."TaskDependency_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: TaskDependency_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."TaskDependency_id_seq" OWNED BY public."TaskDependency".id;


--
-- Name: Task_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Task_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Task_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Task_id_seq" OWNED BY public."Task".id;


--
-- Name: User; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."User" (
    id integer NOT NULL,
    uuid text NOT NULL,
    "oidcSub" text NOT NULL,
    email text,
    name text,
    "avatarUrl" text,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    "companyUuid" text NOT NULL,
    "authType" text DEFAULT 'oidc'::text NOT NULL,
    username text,
    "localEmail" text,
    "passwordHash" text,
    status text DEFAULT 'active'::text NOT NULL,
    "workspaceAdmin" boolean DEFAULT false NOT NULL,
    "sessionVersion" integer DEFAULT 0 NOT NULL,
    "deletedAt" timestamp(3) without time zone,
    "avatarSeed" text DEFAULT (gen_random_uuid())::text NOT NULL,
    "nameCustomized" boolean DEFAULT false NOT NULL
);


--
-- Name: UserCredentialToken; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."UserCredentialToken" (
    uuid text NOT NULL,
    "companyUuid" text NOT NULL,
    "userUuid" text NOT NULL,
    "tokenHash" text NOT NULL,
    purpose text NOT NULL,
    "sessionVersion" integer NOT NULL,
    "expiresAt" timestamp(3) without time zone NOT NULL,
    "usedAt" timestamp(3) without time zone,
    "createdAt" timestamp(3) without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: User_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."User_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: User_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."User_id_seq" OWNED BY public."User".id;


--
-- Name: AcceptanceCriterion id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AcceptanceCriterion" ALTER COLUMN id SET DEFAULT nextval('public."AcceptanceCriterion_id_seq"'::regclass);


--
-- Name: Activity id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Activity" ALTER COLUMN id SET DEFAULT nextval('public."Activity_id_seq"'::regclass);


--
-- Name: Agent id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Agent" ALTER COLUMN id SET DEFAULT nextval('public."Agent_id_seq"'::regclass);


--
-- Name: AgentInstance id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgentInstance" ALTER COLUMN id SET DEFAULT nextval('public."AgentInstance_id_seq"'::regclass);


--
-- Name: AgentSession id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgentSession" ALTER COLUMN id SET DEFAULT nextval('public."AgentSession_id_seq"'::regclass);


--
-- Name: ApiKey id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ApiKey" ALTER COLUMN id SET DEFAULT nextval('public."ApiKey_id_seq"'::regclass);


--
-- Name: Comment id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Comment" ALTER COLUMN id SET DEFAULT nextval('public."Comment_id_seq"'::regclass);


--
-- Name: Company id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Company" ALTER COLUMN id SET DEFAULT nextval('public."Company_id_seq"'::regclass);


--
-- Name: DaemonConnection id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."DaemonConnection" ALTER COLUMN id SET DEFAULT nextval('public."DaemonConnection_id_seq"'::regclass);


--
-- Name: DaemonDirectoryRequest id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."DaemonDirectoryRequest" ALTER COLUMN id SET DEFAULT nextval('public."DaemonDirectoryRequest_id_seq"'::regclass);


--
-- Name: DaemonExecution id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."DaemonExecution" ALTER COLUMN id SET DEFAULT nextval('public."DaemonExecution_id_seq"'::regclass);


--
-- Name: DaemonSession id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."DaemonSession" ALTER COLUMN id SET DEFAULT nextval('public."DaemonSession_id_seq"'::regclass);


--
-- Name: DaemonSessionTurn id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."DaemonSessionTurn" ALTER COLUMN id SET DEFAULT nextval('public."DaemonSessionTurn_id_seq"'::regclass);


--
-- Name: DaemonTranscriptMessage id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."DaemonTranscriptMessage" ALTER COLUMN id SET DEFAULT nextval('public."DaemonTranscriptMessage_id_seq"'::regclass);


--
-- Name: Document id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Document" ALTER COLUMN id SET DEFAULT nextval('public."Document_id_seq"'::regclass);


--
-- Name: ElaborationQuestion id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ElaborationQuestion" ALTER COLUMN id SET DEFAULT nextval('public."ElaborationQuestion_id_seq"'::regclass);


--
-- Name: ElaborationRound id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ElaborationRound" ALTER COLUMN id SET DEFAULT nextval('public."ElaborationRound_id_seq"'::regclass);


--
-- Name: Idea id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Idea" ALTER COLUMN id SET DEFAULT nextval('public."Idea_id_seq"'::regclass);


--
-- Name: Mention id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Mention" ALTER COLUMN id SET DEFAULT nextval('public."Mention_id_seq"'::regclass);


--
-- Name: Notification id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Notification" ALTER COLUMN id SET DEFAULT nextval('public."Notification_id_seq"'::regclass);


--
-- Name: NotificationPreference id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."NotificationPreference" ALTER COLUMN id SET DEFAULT nextval('public."NotificationPreference_id_seq"'::regclass);


--
-- Name: Project id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Project" ALTER COLUMN id SET DEFAULT nextval('public."Project_id_seq"'::regclass);


--
-- Name: ProjectAgentCwdPreference id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ProjectAgentCwdPreference" ALTER COLUMN id SET DEFAULT nextval('public."ProjectAgentCwdPreference_id_seq"'::regclass);


--
-- Name: ProjectGroup id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ProjectGroup" ALTER COLUMN id SET DEFAULT nextval('public."ProjectGroup_id_seq"'::regclass);


--
-- Name: ProjectGroupMember id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ProjectGroupMember" ALTER COLUMN id SET DEFAULT nextval('public."ProjectGroupMember_id_seq"'::regclass);


--
-- Name: ProjectMember id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ProjectMember" ALTER COLUMN id SET DEFAULT nextval('public."ProjectMember_id_seq"'::regclass);


--
-- Name: ProjectVisit id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ProjectVisit" ALTER COLUMN id SET DEFAULT nextval('public."ProjectVisit_id_seq"'::regclass);


--
-- Name: Proposal id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Proposal" ALTER COLUMN id SET DEFAULT nextval('public."Proposal_id_seq"'::regclass);


--
-- Name: ReferenceArtifact id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ReferenceArtifact" ALTER COLUMN id SET DEFAULT nextval('public."ReferenceArtifact_id_seq"'::regclass);


--
-- Name: SessionTaskCheckin id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."SessionTaskCheckin" ALTER COLUMN id SET DEFAULT nextval('public."SessionTaskCheckin_id_seq"'::regclass);


--
-- Name: Task id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Task" ALTER COLUMN id SET DEFAULT nextval('public."Task_id_seq"'::regclass);


--
-- Name: TaskDependency id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."TaskDependency" ALTER COLUMN id SET DEFAULT nextval('public."TaskDependency_id_seq"'::regclass);


--
-- Name: User id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."User" ALTER COLUMN id SET DEFAULT nextval('public."User_id_seq"'::regclass);


--
-- Name: AcceptanceCriterion AcceptanceCriterion_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AcceptanceCriterion"
    ADD CONSTRAINT "AcceptanceCriterion_pkey" PRIMARY KEY (id);


--
-- Name: Activity Activity_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Activity"
    ADD CONSTRAINT "Activity_pkey" PRIMARY KEY (id);


--
-- Name: AgentInstance AgentInstance_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgentInstance"
    ADD CONSTRAINT "AgentInstance_pkey" PRIMARY KEY (id);


--
-- Name: AgentSession AgentSession_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgentSession"
    ADD CONSTRAINT "AgentSession_pkey" PRIMARY KEY (id);


--
-- Name: AgentTeamMember AgentTeamMember_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgentTeamMember"
    ADD CONSTRAINT "AgentTeamMember_pkey" PRIMARY KEY (uuid);


--
-- Name: AgentTeam AgentTeam_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgentTeam"
    ADD CONSTRAINT "AgentTeam_pkey" PRIMARY KEY (uuid);


--
-- Name: Agent Agent_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Agent"
    ADD CONSTRAINT "Agent_pkey" PRIMARY KEY (id);


--
-- Name: ApiKey ApiKey_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ApiKey"
    ADD CONSTRAINT "ApiKey_pkey" PRIMARY KEY (id);


--
-- Name: Comment Comment_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Comment"
    ADD CONSTRAINT "Comment_pkey" PRIMARY KEY (id);


--
-- Name: Company Company_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Company"
    ADD CONSTRAINT "Company_pkey" PRIMARY KEY (id);


--
-- Name: DaemonConnection DaemonConnection_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."DaemonConnection"
    ADD CONSTRAINT "DaemonConnection_pkey" PRIMARY KEY (id);


--
-- Name: DaemonDirectoryRequest DaemonDirectoryRequest_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."DaemonDirectoryRequest"
    ADD CONSTRAINT "DaemonDirectoryRequest_pkey" PRIMARY KEY (id);


--
-- Name: DaemonExecution DaemonExecution_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."DaemonExecution"
    ADD CONSTRAINT "DaemonExecution_pkey" PRIMARY KEY (id);


--
-- Name: DaemonSessionTurn DaemonSessionTurn_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."DaemonSessionTurn"
    ADD CONSTRAINT "DaemonSessionTurn_pkey" PRIMARY KEY (id);


--
-- Name: DaemonSession DaemonSession_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."DaemonSession"
    ADD CONSTRAINT "DaemonSession_pkey" PRIMARY KEY (id);


--
-- Name: DaemonTranscriptMessage DaemonTranscriptMessage_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."DaemonTranscriptMessage"
    ADD CONSTRAINT "DaemonTranscriptMessage_pkey" PRIMARY KEY (id);


--
-- Name: Document Document_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Document"
    ADD CONSTRAINT "Document_pkey" PRIMARY KEY (id);


--
-- Name: ElaborationQuestion ElaborationQuestion_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ElaborationQuestion"
    ADD CONSTRAINT "ElaborationQuestion_pkey" PRIMARY KEY (id);


--
-- Name: ElaborationRound ElaborationRound_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ElaborationRound"
    ADD CONSTRAINT "ElaborationRound_pkey" PRIMARY KEY (id);


--
-- Name: Idea Idea_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Idea"
    ADD CONSTRAINT "Idea_pkey" PRIMARY KEY (id);


--
-- Name: LocalUserAudit LocalUserAudit_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."LocalUserAudit"
    ADD CONSTRAINT "LocalUserAudit_pkey" PRIMARY KEY (uuid);


--
-- Name: Mention Mention_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Mention"
    ADD CONSTRAINT "Mention_pkey" PRIMARY KEY (id);


--
-- Name: NotificationPreference NotificationPreference_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."NotificationPreference"
    ADD CONSTRAINT "NotificationPreference_pkey" PRIMARY KEY (id);


--
-- Name: Notification Notification_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Notification"
    ADD CONSTRAINT "Notification_pkey" PRIMARY KEY (id);


--
-- Name: ProjectAgentCwdPreference ProjectAgentCwdPreference_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ProjectAgentCwdPreference"
    ADD CONSTRAINT "ProjectAgentCwdPreference_pkey" PRIMARY KEY (id);


--
-- Name: ProjectAgentTeam ProjectAgentTeam_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ProjectAgentTeam"
    ADD CONSTRAINT "ProjectAgentTeam_pkey" PRIMARY KEY (uuid);


--
-- Name: ProjectGroupMember ProjectGroupMember_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ProjectGroupMember"
    ADD CONSTRAINT "ProjectGroupMember_pkey" PRIMARY KEY (id);


--
-- Name: ProjectGroup ProjectGroup_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ProjectGroup"
    ADD CONSTRAINT "ProjectGroup_pkey" PRIMARY KEY (id);


--
-- Name: ProjectMember ProjectMember_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ProjectMember"
    ADD CONSTRAINT "ProjectMember_pkey" PRIMARY KEY (id);


--
-- Name: ProjectVisit ProjectVisit_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ProjectVisit"
    ADD CONSTRAINT "ProjectVisit_pkey" PRIMARY KEY (id);


--
-- Name: Project Project_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Project"
    ADD CONSTRAINT "Project_pkey" PRIMARY KEY (id);


--
-- Name: Proposal Proposal_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Proposal"
    ADD CONSTRAINT "Proposal_pkey" PRIMARY KEY (id);


--
-- Name: ReferenceArtifact ReferenceArtifact_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."ReferenceArtifact"
    ADD CONSTRAINT "ReferenceArtifact_pkey" PRIMARY KEY (id);


--
-- Name: SessionTaskCheckin SessionTaskCheckin_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."SessionTaskCheckin"
    ADD CONSTRAINT "SessionTaskCheckin_pkey" PRIMARY KEY (id);


--
-- Name: TaskDependency TaskDependency_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."TaskDependency"
    ADD CONSTRAINT "TaskDependency_pkey" PRIMARY KEY (id);


--
-- Name: Task Task_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Task"
    ADD CONSTRAINT "Task_pkey" PRIMARY KEY (id);


--
-- Name: UserCredentialToken UserCredentialToken_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."UserCredentialToken"
    ADD CONSTRAINT "UserCredentialToken_pkey" PRIMARY KEY (uuid);


--
-- Name: User User_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."User"
    ADD CONSTRAINT "User_pkey" PRIMARY KEY (id);


--
-- Name: AcceptanceCriterion_taskUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "AcceptanceCriterion_taskUuid_idx" ON public."AcceptanceCriterion" USING btree ("taskUuid");


--
-- Name: AcceptanceCriterion_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "AcceptanceCriterion_uuid_key" ON public."AcceptanceCriterion" USING btree (uuid);


--
-- Name: Activity_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Activity_companyUuid_idx" ON public."Activity" USING btree ("companyUuid");


--
-- Name: Activity_createdAt_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Activity_createdAt_idx" ON public."Activity" USING btree ("createdAt");


--
-- Name: Activity_projectUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Activity_projectUuid_idx" ON public."Activity" USING btree ("projectUuid");


--
-- Name: Activity_targetType_targetUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Activity_targetType_targetUuid_idx" ON public."Activity" USING btree ("targetType", "targetUuid");


--
-- Name: Activity_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "Activity_uuid_key" ON public."Activity" USING btree (uuid);


--
-- Name: AgentInstance_agentUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "AgentInstance_agentUuid_idx" ON public."AgentInstance" USING btree ("agentUuid");


--
-- Name: AgentInstance_companyUuid_agentUuid_host_cwd_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "AgentInstance_companyUuid_agentUuid_host_cwd_key" ON public."AgentInstance" USING btree ("companyUuid", "agentUuid", host, cwd);


--
-- Name: AgentInstance_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "AgentInstance_companyUuid_idx" ON public."AgentInstance" USING btree ("companyUuid");


--
-- Name: AgentInstance_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "AgentInstance_uuid_key" ON public."AgentInstance" USING btree (uuid);


--
-- Name: AgentSession_agentUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "AgentSession_agentUuid_idx" ON public."AgentSession" USING btree ("agentUuid");


--
-- Name: AgentSession_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "AgentSession_companyUuid_idx" ON public."AgentSession" USING btree ("companyUuid");


--
-- Name: AgentSession_lastActiveAt_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "AgentSession_lastActiveAt_idx" ON public."AgentSession" USING btree ("lastActiveAt");


--
-- Name: AgentSession_status_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "AgentSession_status_idx" ON public."AgentSession" USING btree (status);


--
-- Name: AgentSession_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "AgentSession_uuid_key" ON public."AgentSession" USING btree (uuid);


--
-- Name: AgentTeamMember_agentUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "AgentTeamMember_agentUuid_idx" ON public."AgentTeamMember" USING btree ("agentUuid");


--
-- Name: AgentTeamMember_teamUuid_role_agentUuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "AgentTeamMember_teamUuid_role_agentUuid_key" ON public."AgentTeamMember" USING btree ("teamUuid", role, "agentUuid");


--
-- Name: AgentTeam_companyUuid_ownerUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "AgentTeam_companyUuid_ownerUuid_idx" ON public."AgentTeam" USING btree ("companyUuid", "ownerUuid");


--
-- Name: AgentTeam_ownerUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "AgentTeam_ownerUuid_idx" ON public."AgentTeam" USING btree ("ownerUuid");


--
-- Name: Agent_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Agent_companyUuid_idx" ON public."Agent" USING btree ("companyUuid");


--
-- Name: Agent_ownerUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Agent_ownerUuid_idx" ON public."Agent" USING btree ("ownerUuid");


--
-- Name: Agent_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "Agent_uuid_key" ON public."Agent" USING btree (uuid);


--
-- Name: ApiKey_agentUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ApiKey_agentUuid_idx" ON public."ApiKey" USING btree ("agentUuid");


--
-- Name: ApiKey_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ApiKey_companyUuid_idx" ON public."ApiKey" USING btree ("companyUuid");


--
-- Name: ApiKey_keyHash_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ApiKey_keyHash_key" ON public."ApiKey" USING btree ("keyHash");


--
-- Name: ApiKey_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ApiKey_uuid_key" ON public."ApiKey" USING btree (uuid);


--
-- Name: Comment_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Comment_companyUuid_idx" ON public."Comment" USING btree ("companyUuid");


--
-- Name: Comment_targetType_targetUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Comment_targetType_targetUuid_idx" ON public."Comment" USING btree ("targetType", "targetUuid");


--
-- Name: Comment_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "Comment_uuid_key" ON public."Comment" USING btree (uuid);


--
-- Name: Company_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "Company_uuid_key" ON public."Company" USING btree (uuid);


--
-- Name: DaemonConnection_agentInstanceUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonConnection_agentInstanceUuid_idx" ON public."DaemonConnection" USING btree ("agentInstanceUuid");


--
-- Name: DaemonConnection_agentUuid_clientType_host_cwd_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "DaemonConnection_agentUuid_clientType_host_cwd_key" ON public."DaemonConnection" USING btree ("agentUuid", "clientType", host, cwd);


--
-- Name: DaemonConnection_agentUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonConnection_agentUuid_idx" ON public."DaemonConnection" USING btree ("agentUuid");


--
-- Name: DaemonConnection_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonConnection_companyUuid_idx" ON public."DaemonConnection" USING btree ("companyUuid");


--
-- Name: DaemonConnection_lastSeenAt_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonConnection_lastSeenAt_idx" ON public."DaemonConnection" USING btree ("lastSeenAt");


--
-- Name: DaemonConnection_status_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonConnection_status_idx" ON public."DaemonConnection" USING btree (status);


--
-- Name: DaemonConnection_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "DaemonConnection_uuid_key" ON public."DaemonConnection" USING btree (uuid);


--
-- Name: DaemonDirectoryRequest_agentUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonDirectoryRequest_agentUuid_idx" ON public."DaemonDirectoryRequest" USING btree ("agentUuid");


--
-- Name: DaemonDirectoryRequest_callerUserUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonDirectoryRequest_callerUserUuid_idx" ON public."DaemonDirectoryRequest" USING btree ("callerUserUuid");


--
-- Name: DaemonDirectoryRequest_companyUuid_callerUserUuid_createdAt_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonDirectoryRequest_companyUuid_callerUserUuid_createdAt_idx" ON public."DaemonDirectoryRequest" USING btree ("companyUuid", "callerUserUuid", "createdAt");


--
-- Name: DaemonDirectoryRequest_deadlineAt_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonDirectoryRequest_deadlineAt_idx" ON public."DaemonDirectoryRequest" USING btree ("deadlineAt");


--
-- Name: DaemonDirectoryRequest_targetConnectionUuid_status_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonDirectoryRequest_targetConnectionUuid_status_idx" ON public."DaemonDirectoryRequest" USING btree ("targetConnectionUuid", status);


--
-- Name: DaemonDirectoryRequest_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "DaemonDirectoryRequest_uuid_key" ON public."DaemonDirectoryRequest" USING btree (uuid);


--
-- Name: DaemonExecution_companyUuid_agentUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonExecution_companyUuid_agentUuid_idx" ON public."DaemonExecution" USING btree ("companyUuid", "agentUuid");


--
-- Name: DaemonExecution_connectionUuid_entityType_entityUuid_sessio_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "DaemonExecution_connectionUuid_entityType_entityUuid_sessio_key" ON public."DaemonExecution" USING btree ("connectionUuid", "entityType", "entityUuid", "sessionId");


--
-- Name: DaemonExecution_connectionUuid_status_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonExecution_connectionUuid_status_idx" ON public."DaemonExecution" USING btree ("connectionUuid", status);


--
-- Name: DaemonExecution_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "DaemonExecution_uuid_key" ON public."DaemonExecution" USING btree (uuid);


--
-- Name: DaemonSessionTurn_admissionUuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "DaemonSessionTurn_admissionUuid_key" ON public."DaemonSessionTurn" USING btree ("admissionUuid");


--
-- Name: DaemonSessionTurn_sessionUuid_seq_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "DaemonSessionTurn_sessionUuid_seq_key" ON public."DaemonSessionTurn" USING btree ("sessionUuid", seq);


--
-- Name: DaemonSessionTurn_sessionUuid_status_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonSessionTurn_sessionUuid_status_idx" ON public."DaemonSessionTurn" USING btree ("sessionUuid", status);


--
-- Name: DaemonSessionTurn_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "DaemonSessionTurn_uuid_key" ON public."DaemonSessionTurn" USING btree (uuid);


--
-- Name: DaemonSessionTurn_wakeNotificationUuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "DaemonSessionTurn_wakeNotificationUuid_key" ON public."DaemonSessionTurn" USING btree ("wakeNotificationUuid");


--
-- Name: DaemonSessionTurn_wakeTargetConnectionUuid_status_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonSessionTurn_wakeTargetConnectionUuid_status_idx" ON public."DaemonSessionTurn" USING btree ("wakeTargetConnectionUuid", status);


--
-- Name: DaemonSession_agentUuid_cliHost_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonSession_agentUuid_cliHost_idx" ON public."DaemonSession" USING btree ("agentUuid", "cliHost");


--
-- Name: DaemonSession_agentUuid_sessionId_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "DaemonSession_agentUuid_sessionId_key" ON public."DaemonSession" USING btree ("agentUuid", "sessionId");


--
-- Name: DaemonSession_companyUuid_agentUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonSession_companyUuid_agentUuid_idx" ON public."DaemonSession" USING btree ("companyUuid", "agentUuid");


--
-- Name: DaemonSession_originConnectionUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonSession_originConnectionUuid_idx" ON public."DaemonSession" USING btree ("originConnectionUuid");


--
-- Name: DaemonSession_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "DaemonSession_uuid_key" ON public."DaemonSession" USING btree (uuid);


--
-- Name: DaemonTranscriptMessage_turnUuid_seq_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "DaemonTranscriptMessage_turnUuid_seq_idx" ON public."DaemonTranscriptMessage" USING btree ("turnUuid", seq);


--
-- Name: DaemonTranscriptMessage_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "DaemonTranscriptMessage_uuid_key" ON public."DaemonTranscriptMessage" USING btree (uuid);


--
-- Name: Document_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Document_companyUuid_idx" ON public."Document" USING btree ("companyUuid");


--
-- Name: Document_projectUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Document_projectUuid_idx" ON public."Document" USING btree ("projectUuid");


--
-- Name: Document_proposalUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Document_proposalUuid_idx" ON public."Document" USING btree ("proposalUuid");


--
-- Name: Document_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "Document_uuid_key" ON public."Document" USING btree (uuid);


--
-- Name: ElaborationQuestion_roundUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ElaborationQuestion_roundUuid_idx" ON public."ElaborationQuestion" USING btree ("roundUuid");


--
-- Name: ElaborationQuestion_roundUuid_questionId_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ElaborationQuestion_roundUuid_questionId_key" ON public."ElaborationQuestion" USING btree ("roundUuid", "questionId");


--
-- Name: ElaborationQuestion_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ElaborationQuestion_uuid_key" ON public."ElaborationQuestion" USING btree (uuid);


--
-- Name: ElaborationRound_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ElaborationRound_companyUuid_idx" ON public."ElaborationRound" USING btree ("companyUuid");


--
-- Name: ElaborationRound_ideaUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ElaborationRound_ideaUuid_idx" ON public."ElaborationRound" USING btree ("ideaUuid");


--
-- Name: ElaborationRound_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ElaborationRound_uuid_key" ON public."ElaborationRound" USING btree (uuid);


--
-- Name: Idea_assigneeUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Idea_assigneeUuid_idx" ON public."Idea" USING btree ("assigneeUuid");


--
-- Name: Idea_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Idea_companyUuid_idx" ON public."Idea" USING btree ("companyUuid");


--
-- Name: Idea_parentUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Idea_parentUuid_idx" ON public."Idea" USING btree ("parentUuid");


--
-- Name: Idea_projectUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Idea_projectUuid_idx" ON public."Idea" USING btree ("projectUuid");


--
-- Name: Idea_status_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Idea_status_idx" ON public."Idea" USING btree (status);


--
-- Name: Idea_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "Idea_uuid_key" ON public."Idea" USING btree (uuid);


--
-- Name: LocalUserAudit_companyUuid_createdAt_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "LocalUserAudit_companyUuid_createdAt_idx" ON public."LocalUserAudit" USING btree ("companyUuid", "createdAt");


--
-- Name: LocalUserAudit_targetUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "LocalUserAudit_targetUuid_idx" ON public."LocalUserAudit" USING btree ("targetUuid");


--
-- Name: Mention_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Mention_companyUuid_idx" ON public."Mention" USING btree ("companyUuid");


--
-- Name: Mention_mentionedType_mentionedUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Mention_mentionedType_mentionedUuid_idx" ON public."Mention" USING btree ("mentionedType", "mentionedUuid");


--
-- Name: Mention_sourceType_sourceUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Mention_sourceType_sourceUuid_idx" ON public."Mention" USING btree ("sourceType", "sourceUuid");


--
-- Name: Mention_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "Mention_uuid_key" ON public."Mention" USING btree (uuid);


--
-- Name: NotificationPreference_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "NotificationPreference_companyUuid_idx" ON public."NotificationPreference" USING btree ("companyUuid");


--
-- Name: NotificationPreference_ownerType_ownerUuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "NotificationPreference_ownerType_ownerUuid_key" ON public."NotificationPreference" USING btree ("ownerType", "ownerUuid");


--
-- Name: NotificationPreference_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "NotificationPreference_uuid_key" ON public."NotificationPreference" USING btree (uuid);


--
-- Name: Notification_companyUuid_recipientUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Notification_companyUuid_recipientUuid_idx" ON public."Notification" USING btree ("companyUuid", "recipientUuid");


--
-- Name: Notification_entityType_entityUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Notification_entityType_entityUuid_idx" ON public."Notification" USING btree ("entityType", "entityUuid");


--
-- Name: Notification_projectUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Notification_projectUuid_idx" ON public."Notification" USING btree ("projectUuid");


--
-- Name: Notification_recipientType_recipientUuid_readAt_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Notification_recipientType_recipientUuid_readAt_idx" ON public."Notification" USING btree ("recipientType", "recipientUuid", "readAt");


--
-- Name: Notification_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "Notification_uuid_key" ON public."Notification" USING btree (uuid);


--
-- Name: ProjectAgentCwdPreference_agentUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ProjectAgentCwdPreference_agentUuid_idx" ON public."ProjectAgentCwdPreference" USING btree ("agentUuid");


--
-- Name: ProjectAgentCwdPreference_anchorAgentInstanceUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ProjectAgentCwdPreference_anchorAgentInstanceUuid_idx" ON public."ProjectAgentCwdPreference" USING btree ("anchorAgentInstanceUuid");


--
-- Name: ProjectAgentCwdPreference_companyUuid_projectUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ProjectAgentCwdPreference_companyUuid_projectUuid_idx" ON public."ProjectAgentCwdPreference" USING btree ("companyUuid", "projectUuid");


--
-- Name: ProjectAgentCwdPreference_projectUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ProjectAgentCwdPreference_projectUuid_idx" ON public."ProjectAgentCwdPreference" USING btree ("projectUuid");


--
-- Name: ProjectAgentCwdPreference_userUuid_projectUuid_agentUuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ProjectAgentCwdPreference_userUuid_projectUuid_agentUuid_key" ON public."ProjectAgentCwdPreference" USING btree ("userUuid", "projectUuid", "agentUuid");


--
-- Name: ProjectAgentCwdPreference_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ProjectAgentCwdPreference_uuid_key" ON public."ProjectAgentCwdPreference" USING btree (uuid);


--
-- Name: ProjectAgentTeam_companyUuid_ownerUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ProjectAgentTeam_companyUuid_ownerUuid_idx" ON public."ProjectAgentTeam" USING btree ("companyUuid", "ownerUuid");


--
-- Name: ProjectAgentTeam_ownerUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ProjectAgentTeam_ownerUuid_idx" ON public."ProjectAgentTeam" USING btree ("ownerUuid");


--
-- Name: ProjectAgentTeam_projectUuid_ownerUuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ProjectAgentTeam_projectUuid_ownerUuid_key" ON public."ProjectAgentTeam" USING btree ("projectUuid", "ownerUuid");


--
-- Name: ProjectAgentTeam_templateUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ProjectAgentTeam_templateUuid_idx" ON public."ProjectAgentTeam" USING btree ("templateUuid");


--
-- Name: ProjectGroupMember_companyUuid_userUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ProjectGroupMember_companyUuid_userUuid_idx" ON public."ProjectGroupMember" USING btree ("companyUuid", "userUuid");


--
-- Name: ProjectGroupMember_groupUuid_userUuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ProjectGroupMember_groupUuid_userUuid_key" ON public."ProjectGroupMember" USING btree ("groupUuid", "userUuid");


--
-- Name: ProjectGroupMember_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ProjectGroupMember_uuid_key" ON public."ProjectGroupMember" USING btree (uuid);


--
-- Name: ProjectGroup_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ProjectGroup_companyUuid_idx" ON public."ProjectGroup" USING btree ("companyUuid");


--
-- Name: ProjectGroup_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ProjectGroup_uuid_key" ON public."ProjectGroup" USING btree (uuid);


--
-- Name: ProjectMember_companyUuid_userUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ProjectMember_companyUuid_userUuid_idx" ON public."ProjectMember" USING btree ("companyUuid", "userUuid");


--
-- Name: ProjectMember_projectUuid_userUuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ProjectMember_projectUuid_userUuid_key" ON public."ProjectMember" USING btree ("projectUuid", "userUuid");


--
-- Name: ProjectMember_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ProjectMember_uuid_key" ON public."ProjectMember" USING btree (uuid);


--
-- Name: ProjectVisit_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ProjectVisit_companyUuid_idx" ON public."ProjectVisit" USING btree ("companyUuid");


--
-- Name: ProjectVisit_userUuid_lastVisitedAt_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ProjectVisit_userUuid_lastVisitedAt_idx" ON public."ProjectVisit" USING btree ("userUuid", "lastVisitedAt");


--
-- Name: ProjectVisit_userUuid_pinnedAt_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ProjectVisit_userUuid_pinnedAt_idx" ON public."ProjectVisit" USING btree ("userUuid", "pinnedAt");


--
-- Name: ProjectVisit_userUuid_projectUuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ProjectVisit_userUuid_projectUuid_key" ON public."ProjectVisit" USING btree ("userUuid", "projectUuid");


--
-- Name: ProjectVisit_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ProjectVisit_uuid_key" ON public."ProjectVisit" USING btree (uuid);


--
-- Name: Project_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Project_companyUuid_idx" ON public."Project" USING btree ("companyUuid");


--
-- Name: Project_companyUuid_visibility_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Project_companyUuid_visibility_idx" ON public."Project" USING btree ("companyUuid", visibility);


--
-- Name: Project_groupUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Project_groupUuid_idx" ON public."Project" USING btree ("groupUuid");


--
-- Name: Project_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "Project_uuid_key" ON public."Project" USING btree (uuid);


--
-- Name: Proposal_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Proposal_companyUuid_idx" ON public."Proposal" USING btree ("companyUuid");


--
-- Name: Proposal_projectUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Proposal_projectUuid_idx" ON public."Proposal" USING btree ("projectUuid");


--
-- Name: Proposal_status_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Proposal_status_idx" ON public."Proposal" USING btree (status);


--
-- Name: Proposal_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "Proposal_uuid_key" ON public."Proposal" USING btree (uuid);


--
-- Name: ReferenceArtifact_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ReferenceArtifact_companyUuid_idx" ON public."ReferenceArtifact" USING btree ("companyUuid");


--
-- Name: ReferenceArtifact_targetType_targetUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ReferenceArtifact_targetType_targetUuid_idx" ON public."ReferenceArtifact" USING btree ("targetType", "targetUuid");


--
-- Name: ReferenceArtifact_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ReferenceArtifact_uuid_key" ON public."ReferenceArtifact" USING btree (uuid);


--
-- Name: SessionTaskCheckin_sessionUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "SessionTaskCheckin_sessionUuid_idx" ON public."SessionTaskCheckin" USING btree ("sessionUuid");


--
-- Name: SessionTaskCheckin_sessionUuid_taskUuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "SessionTaskCheckin_sessionUuid_taskUuid_key" ON public."SessionTaskCheckin" USING btree ("sessionUuid", "taskUuid");


--
-- Name: SessionTaskCheckin_taskUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "SessionTaskCheckin_taskUuid_idx" ON public."SessionTaskCheckin" USING btree ("taskUuid");


--
-- Name: TaskDependency_dependsOnUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "TaskDependency_dependsOnUuid_idx" ON public."TaskDependency" USING btree ("dependsOnUuid");


--
-- Name: TaskDependency_taskUuid_dependsOnUuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "TaskDependency_taskUuid_dependsOnUuid_key" ON public."TaskDependency" USING btree ("taskUuid", "dependsOnUuid");


--
-- Name: TaskDependency_taskUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "TaskDependency_taskUuid_idx" ON public."TaskDependency" USING btree ("taskUuid");


--
-- Name: Task_assigneeUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Task_assigneeUuid_idx" ON public."Task" USING btree ("assigneeUuid");


--
-- Name: Task_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Task_companyUuid_idx" ON public."Task" USING btree ("companyUuid");


--
-- Name: Task_ideaUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Task_ideaUuid_idx" ON public."Task" USING btree ("ideaUuid");


--
-- Name: Task_projectUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Task_projectUuid_idx" ON public."Task" USING btree ("projectUuid");


--
-- Name: Task_proposalUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Task_proposalUuid_idx" ON public."Task" USING btree ("proposalUuid");


--
-- Name: Task_status_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "Task_status_idx" ON public."Task" USING btree (status);


--
-- Name: Task_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "Task_uuid_key" ON public."Task" USING btree (uuid);


--
-- Name: UserCredentialToken_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "UserCredentialToken_companyUuid_idx" ON public."UserCredentialToken" USING btree ("companyUuid");


--
-- Name: UserCredentialToken_tokenHash_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "UserCredentialToken_tokenHash_key" ON public."UserCredentialToken" USING btree ("tokenHash");


--
-- Name: UserCredentialToken_userUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "UserCredentialToken_userUuid_idx" ON public."UserCredentialToken" USING btree ("userUuid");


--
-- Name: User_companyUuid_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "User_companyUuid_idx" ON public."User" USING btree ("companyUuid");


--
-- Name: User_companyUuid_localEmail_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "User_companyUuid_localEmail_key" ON public."User" USING btree ("companyUuid", "localEmail");


--
-- Name: User_companyUuid_oidcSub_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "User_companyUuid_oidcSub_key" ON public."User" USING btree ("companyUuid", "oidcSub");


--
-- Name: User_companyUuid_username_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "User_companyUuid_username_key" ON public."User" USING btree ("companyUuid", username);


--
-- Name: User_uuid_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "User_uuid_key" ON public."User" USING btree (uuid);


--
-- PostgreSQL database dump complete
--


