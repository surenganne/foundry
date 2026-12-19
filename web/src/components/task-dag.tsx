"use client";

import { useMemo } from "react";
import {
  ReactFlow,
  Background,
  Controls,
  type Node,
  type Edge,
  type NodeProps,
  Handle,
  Position,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import dagre from "dagre";
import { useTranslations } from "next-intl";
import { Badge } from "@/components/ui/badge";
import { useDarkClass } from "@/hooks/use-dark-class";
import { TONE_BADGE, TONE_SOLID, toneColor, toneForTask } from "@/lib/status-tone";

const statusColors: Record<string, string> = Object.fromEntries(
  ["open", "assigned", "in_progress", "to_verify", "done", "closed"].map((k) => [k, TONE_BADGE[toneForTask(k)]]),
);

const priorityI18nKeys: Record<string, string> = {
  low: "priority.low",
  medium: "priority.medium",
  high: "priority.high",
  critical: "priority.critical",
};

const statusI18nKeys: Record<string, string> = {
  open: "status.open",
  assigned: "status.assigned",
  in_progress: "status.inProgress",
  to_verify: "status.toVerify",
  done: "status.done",
  closed: "status.closed",
};

const priorityDotColors: Record<string, string> = {
  low: TONE_SOLID.neutral,
  medium: TONE_SOLID.warning,
  high: TONE_SOLID.danger,
  critical: "bg-destructive",
};

export interface TaskNodeData {
  title: string;
  status: string;
  priority: string;
  proposalUuid: string | null;
  [key: string]: unknown;
}

function TaskNode({ data }: NodeProps<Node<TaskNodeData>>) {
  const t = useTranslations();

  return (
    <div className="rounded-lg border-2 border-border bg-card px-4 py-3 shadow-sm min-w-[200px] max-w-[260px] cursor-pointer hover:border-primary transition-colors">
      <Handle type="target" position={Position.Top} className="!bg-primary !w-2 !h-2" />
      <div className="flex items-center gap-2 mb-1.5">
        <Badge className={`text-[11px] ${statusColors[data.status] || ""}`}>
          {t(statusI18nKeys[data.status] || data.status)}
        </Badge>
        <div className="flex items-center gap-1">
          <div className={`h-1.5 w-1.5 rounded-full ${priorityDotColors[data.priority] || ""}`} />
          <span className="text-[11px] text-muted-foreground">{t(priorityI18nKeys[data.priority] || data.priority)}</span>
        </div>
      </div>
      <p className="text-xs font-medium text-foreground leading-snug line-clamp-2">
        {data.title}
      </p>
      <Handle type="source" position={Position.Bottom} className="!bg-primary !w-2 !h-2" />
    </div>
  );
}

function CompactTaskNode({ data }: NodeProps<Node<TaskNodeData>>) {
  const borderColor = toneColor(toneForTask(data.status));

  return (
    <div
      className="rounded-md border-[1.5px] bg-card px-2.5 py-1.5 shadow-sm"
      style={{ borderColor, width: COMPACT_NODE_WIDTH }}
    >
      <Handle type="target" position={Position.Top} className="!bg-primary !w-1.5 !h-1.5" />
      <p className="text-[11px] font-medium text-foreground leading-tight line-clamp-2">
        {data.title}
      </p>
      <Handle type="source" position={Position.Bottom} className="!bg-primary !w-1.5 !h-1.5" />
    </div>
  );
}

const nodeTypes = { taskNode: TaskNode };
const compactNodeTypes = { taskNode: CompactTaskNode };

const NODE_WIDTH = 240;
const NODE_HEIGHT = 80;
const COMPACT_NODE_WIDTH = 150;
const COMPACT_NODE_HEIGHT = 50;

const defaultEdgeStyle = {
  animated: true,
  style: { stroke: "hsl(var(--primary))", strokeWidth: 2 },
  markerEnd: { type: "arrowclosed" as const, color: "hsl(var(--primary))" },
};

const compactEdgeStyle = {
  animated: true,
  style: { stroke: "hsl(var(--primary))", strokeWidth: 1.5 },
  markerEnd: { type: "arrowclosed" as const, color: "hsl(var(--primary))" },
};

// Wheel model (idea 9d326265, elaboration round 3 — "protect mouse-wheel zoom"):
// all DAG mounts use ReactFlow's default wheel-zoom — a plain wheel zooms around
// the cursor, a pinch zooms, and drag pans. The interactive mounts (tasks view +
// proposal editor) set the same inline zoomOnScroll/panOnDrag this readonly
// preview <ReactFlow> uses, so all three converge on the default behavior and no
// custom wheel listener is needed.

function getLayoutedElements(
  nodes: Node<TaskNodeData>[],
  edges: Edge[],
  options?: { nodeWidth?: number; nodeHeight?: number; nodesep?: number; ranksep?: number }
): { nodes: Node<TaskNodeData>[]; edges: Edge[] } {
  const nw = options?.nodeWidth ?? NODE_WIDTH;
  const nh = options?.nodeHeight ?? NODE_HEIGHT;
  const g = new dagre.graphlib.Graph();
  g.setDefaultEdgeLabel(() => ({}));
  g.setGraph({
    rankdir: "TB",
    nodesep: options?.nodesep ?? 50,
    ranksep: options?.ranksep ?? 80,
  });

  nodes.forEach((node) => {
    g.setNode(node.id, { width: nw, height: nh });
  });

  edges.forEach((edge) => {
    g.setEdge(edge.source, edge.target);
  });

  dagre.layout(g);

  const layoutedNodes = nodes.map((node) => {
    const nodeWithPosition = g.node(node.id);
    return {
      ...node,
      position: {
        x: nodeWithPosition.x - nw / 2,
        y: nodeWithPosition.y - nh / 2,
      },
    };
  });

  return { nodes: layoutedNodes, edges };
}

export interface TaskDagTask {
  uuid: string;
  title: string;
  status: string;
  priority: string;
  proposalUuid?: string | null;
}

export interface TaskDagEdge {
  from: string;
  to: string;
}

export interface TaskDagProps {
  tasks: TaskDagTask[];
  edges: TaskDagEdge[];
  readonly?: boolean;
  compact?: boolean;
  height?: number;
  onNodeClick?: (taskUuid: string) => void;
  className?: string;
}

export function TaskDag({
  tasks,
  edges: edgeData,
  readonly = false,
  compact = false,
  height,
  onNodeClick,
  className,
}: TaskDagProps) {
  const t = useTranslations();
  const isDark = useDarkClass();

  const { layoutedNodes, layoutedEdges } = useMemo(() => {
    const rawNodes: Node<TaskNodeData>[] = tasks.map((task) => ({
      id: task.uuid,
      type: "taskNode",
      position: { x: 0, y: 0 },
      data: {
        title: task.title,
        status: task.status,
        priority: task.priority,
        proposalUuid: task.proposalUuid ?? null,
      },
    }));

    // edges: from = taskUuid (depends on), to = dependsOnUuid
    // In visualization: dependsOnUuid -> taskUuid (arrow from dependency to dependent)
    const rawEdges: Edge[] = edgeData.map((e, i) => ({
      id: `e-${i}`,
      source: e.to,    // dependsOnUuid (the upstream task)
      target: e.from,   // taskUuid (the task that depends on it)
      ...(compact ? compactEdgeStyle : defaultEdgeStyle),
    }));

    const layoutOptions = compact
      ? { nodeWidth: COMPACT_NODE_WIDTH, nodeHeight: COMPACT_NODE_HEIGHT, nodesep: 20, ranksep: 40 }
      : undefined;
    const result = getLayoutedElements(rawNodes, rawEdges, layoutOptions);
    return { layoutedNodes: result.nodes, layoutedEdges: result.edges };
  }, [tasks, edgeData, compact]);

  if (tasks.length === 0) {
    return (
      <div
        className={`flex items-center justify-center text-sm text-muted-foreground ${className || ""}`}
        style={height ? { height } : undefined}
      >
        {t("tasks.noTasksToDisplay")}
      </div>
    );
  }

  return (
    <div
      className={`rounded-[10px] border border-border bg-secondary ${className || ""}`}
      style={height ? { height } : undefined}
    >
      <ReactFlow
        colorMode={isDark ? "dark" : "light"}
        nodes={layoutedNodes}
        edges={layoutedEdges}
        nodeTypes={compact ? compactNodeTypes : nodeTypes}
        onNodeClick={
          onNodeClick
            ? (_event, node) => onNodeClick(node.id)
            : undefined
        }
        fitView
        fitViewOptions={{ padding: 0.2 }}
        minZoom={0.3}
        maxZoom={1.5}
        proOptions={{ hideAttribution: true }}
        nodesDraggable={!readonly}
        nodesConnectable={!readonly}
        elementsSelectable={!readonly}
        panOnDrag={true}
        zoomOnScroll={true}
      >
        <Background color="hsl(var(--border))" gap={20} />
        {!readonly && (
          <Controls
            className="[&>button]:border-border [&>button]:bg-card [&>button]:text-foreground [&>button:hover]:bg-background"
          />
        )}
      </ReactFlow>
    </div>
  );
}

// Re-export for use by the original dag-view.tsx
export { getLayoutedElements, nodeTypes, defaultEdgeStyle, NODE_WIDTH, NODE_HEIGHT };
