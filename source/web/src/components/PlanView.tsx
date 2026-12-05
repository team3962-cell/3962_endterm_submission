import { useEffect, useLayoutEffect, useRef, useState, type PointerEvent } from "react";
import { createPortal } from "react-dom";
import {
  describeKind,
  describeNodeSummary,
  describeParents,
  describeResult,
  describeStep,
} from "../dagDescribe";
import {
  annotateAddressesWithNames,
  extractToolName,
  formatOutputSourceBadge,
  formatSigningOutputSummary,
  isSigningTool,
  mergePlanSteps,
  normalizeNodeStatus,
  renderTimeMarkers,
} from "../state";
import type { NodeProgress, PlannedNode } from "../types";

export interface PlanViewProps {
  plannedNodes: PlannedNode[];
  graphEvents: NodeProgress[];
  compactForSigning?: boolean;
  runFinished?: boolean;
  displayNames?: Record<string, string>;
}

const FRIENDLY_TOOL_LABELS: Record<string, string> = {
  get_bal: "Get balance",
  math: "Compute",
  send: "Send",
  swap: "Swap",
  swap_and_send: "Swap and send",
  approve: "Approve",
  approve_permit2: "Approve Permit2",
  sign_permit2_permit: "Sign Permit2 permit",
  set_permit2_allowance: "Permit2 allowance",
  permit2_transferfrom: "Permit2 transfer",
  permit: "Sign permit",
  transferfrom: "TransferFrom",
  revoke_allowance: "Revoke allowance",
  allowance: "Check allowance",
  get_permit2_allowance: "Check Permit2 allowance",
  get_permit2_expiry_time: "Permit2 expiry",
  list_approvals: "Your approvals",
  check_registry: "Check contacts",
  get_exchange_Rate: "Exchange rate",
  get_exchange_rate: "Exchange rate",
  doc_search: "Search docs",
  product_info: "App info",
  websearch: "Web search",
  ask_user: "Ask you",
};

function friendlyToolLabel(toolName: string, nodeType: string, fallbackId: string): string {
  if (nodeType === "cond") {
    return "Condition";
  }
  if (toolName && FRIENDLY_TOOL_LABELS[toolName]) {
    return FRIENDLY_TOOL_LABELS[toolName];
  }
  return toolName || nodeType || fallbackId;
}

const TIP_WIDTH = 300;
const TIP_HEIGHT = 168;

function placeNear(el: HTMLElement): { top: number; left: number } {
  const rect = el.getBoundingClientRect();
  const graphRect = el.closest(".kibo-graph-card")?.getBoundingClientRect();
  const minLeft = graphRect ? Math.max(12, graphRect.left) : 12;
  const maxLeft = Math.max(minLeft, window.innerWidth - TIP_WIDTH - 12);
  let left = rect.left + rect.width / 2 - TIP_WIDTH / 2;
  left = Math.max(minLeft, Math.min(left, maxLeft));
  const below = rect.bottom + 10;
  const above = rect.top - TIP_HEIGHT - 10;
  const top = below + TIP_HEIGHT > window.innerHeight - 8 && above > 8 ? above : below;
  return { top, left };
}

type SemanticCategory = "waiting" | "running" | "done" | "failed" | "skipped";
type MergedStep = ReturnType<typeof mergePlanSteps>[number];

type NodeBox = { x: number; y: number; w: number; h: number };

type EdgeEnds = {
  key: string;
  parentId: string;
  childId: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
};

const EDGE_IDLE = "#3f4754";
const EDGE_SKIP = "#3f4754";

function getSemanticCategory(step: MergedStep): SemanticCategory {
  const base = normalizeNodeStatus(step.progress?.status).category;
  if (base === "done" && (step.type === "cond" || step.kind === "condition")) {
    const out = step.progress?.output;
    if (typeof out === "string" && out.trim().toLowerCase() === "false") {
      return "failed";
    }
  }
  return base;
}

function edgeStroke(
  parentCategory: SemanticCategory,
  childCategory: SemanticCategory
): { baseColor: string; dimmed: boolean; animated: boolean } {
  if (childCategory === "skipped" || parentCategory === "skipped") {
    return { baseColor: EDGE_SKIP, dimmed: true, animated: false };
  }
  if (parentCategory === "done") {
    return { baseColor: EDGE_IDLE, dimmed: false, animated: true };
  }
  return { baseColor: EDGE_IDLE, dimmed: false, animated: false };
}

function anchorPoint(
  box: NodeBox,
  side: "left" | "right",
  index: number,
  count: number
): { x: number; y: number } {
  const spread = count <= 1 ? 0 : (index - (count - 1) / 2) * 14;
  if (side === "right") {
    return { x: box.x + box.w, y: box.y + box.h / 2 + spread };
  }
  return { x: box.x, y: box.y + box.h / 2 + spread };
}

function edgePath(
  x1: number,
  y1: number,
  x2: number,
  y2: number
): { d: string; head: string } {
  const headLen = 8;
  const dir = x2 >= x1 ? 1 : -1;
  const lineX = x2 - dir * headLen;
  const span = Math.max(24, Math.abs(x2 - x1) * 0.45);
  const d = `M ${x1} ${y1} C ${x1 + dir * span} ${y1}, ${lineX - dir * span} ${y2}, ${lineX} ${y2}`;
  const head = `M ${x2} ${y2} L ${lineX} ${y2 - 4.5} L ${lineX} ${y2 + 4.5} Z`;
  return { d, head };
}

function hoverResult(
  step: MergedStep,
  displayNames?: Record<string, string>
): { text: string; source: string | null; isError: boolean } | null {
  if (step.progress?.error) {
    return {
      text: annotateAddressesWithNames(step.progress.error, displayNames),
      source: null,
      isError: true,
    };
  }
  const output = step.progress?.output;
  if (output === undefined || output === "") return null;
  const tool = extractToolName(step.call);
  const canParseTx = Boolean(tool && isSigningTool(tool) && !step.progress?.source);
  const signing = canParseTx ? formatSigningOutputSummary(output) : null;
  const text = signing
    ? annotateAddressesWithNames(signing.headline, displayNames)
    : describeResult(
        renderTimeMarkers(output, step.progress?.receivedAt ?? 0, Date.now()),
        displayNames,
        canParseTx ? tool ?? undefined : undefined
      );
  const source = formatOutputSourceBadge(step.progress?.source);
  return { text, source: source || null, isError: false };
}

function cardLiveSubtitle(
  step: MergedStep,
  semantic: SemanticCategory,
  displayNames?: Record<string, string>
): string {
  if (step.progress?.error) {
    return annotateAddressesWithNames(step.progress.error, displayNames);
  }
  if (semantic === "done" || semantic === "failed") {
    const output = step.progress?.output;
    if (output !== undefined && output !== "") {
      const trimmed = output.trim();
      if (step.type === "cond" || step.kind === "condition") {
        if (trimmed.toLowerCase() === "false") return "Condition not met";
        if (trimmed.toLowerCase() === "true") return "Condition met";
      }
      const tool = extractToolName(step.call);
      const canParseTx = Boolean(tool && isSigningTool(tool) && !step.progress?.source);
      const signing = canParseTx ? formatSigningOutputSummary(output) : null;
      if (signing) {
        return annotateAddressesWithNames(signing.headline, displayNames);
      }
      return describeResult(
        renderTimeMarkers(output, step.progress?.receivedAt ?? 0, Date.now()),
        displayNames,
        canParseTx ? tool ?? undefined : undefined
      );
    }
    if (semantic === "failed") return "Failed";
  }
  return describeNodeSummary(step.type, step.call, displayNames);
}

function buildLayeredColumns(steps: MergedStep[]): {
  maxLayer: number;
  columns: Map<number, MergedStep[]>;
} {
  const layerMap = new Map<string, number>();
  for (const step of steps) {
    let maxParentLayer = -1;
    for (const pid of step.parents) {
      const pLayer = layerMap.get(pid);
      if (pLayer !== undefined && pLayer > maxParentLayer) {
        maxParentLayer = pLayer;
      }
    }
    layerMap.set(step.id, maxParentLayer + 1);
  }

  const columns = new Map<number, MergedStep[]>();
  let maxLayer = 0;
  for (const step of steps) {
    const layer = layerMap.get(step.id) ?? 0;
    if (layer > maxLayer) maxLayer = layer;
    const col = columns.get(layer) ?? [];
    col.push(step);
    columns.set(layer, col);
  }

  return { maxLayer, columns };
}

const GRAPH_STEP_MS = 700;

export function PlanView({
  plannedNodes,
  graphEvents,
  compactForSigning = false,
  runFinished = false,
  displayNames,
}: PlanViewProps) {
  const [minimized, setMinimized] = useState(false);
  const [userZoomPct, setUserZoomPct] = useState<number | null>(null);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [isPanning, setIsPanning] = useState(false);
  const [graphHeight, setGraphHeight] = useState(172);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [hoverBox, setHoverBox] = useState<{ top: number; left: number } | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const panDragRef = useRef<{
    startX: number;
    startY: number;
    origX: number;
    origY: number;
    moved: boolean;
  } | null>(null);
  const suppressClickRef = useRef(false);
  const resizeDragRef = useRef<{ startY: number; origH: number } | null>(null);
  const hoverElRef = useRef<HTMLElement | null>(null);
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const flowRef = useRef<HTMLDivElement | null>(null);
  const nodeRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const edgeSigRef = useRef("");
  const [edgeEnds, setEdgeEnds] = useState<EdgeEnds[]>([]);
  const [flowSize, setFlowSize] = useState({ w: 0, h: 0 });
  const [canvasSize, setCanvasSize] = useState({ w: 0, h: 0 });
  const [shownCount, setShownCount] = useState(() => (runFinished ? graphEvents.length : 0));
  const [reduceMotion, setReduceMotion] = useState(
    () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );

  const planSignature = plannedNodes.map((node) => `${node.id}:${node.call}`).join("|");
  const visibleCount = reduceMotion ? graphEvents.length : shownCount;
  const shownStatuses: Record<string, NodeProgress> = {};
  for (const event of graphEvents.slice(0, visibleCount)) {
    shownStatuses[event.id] = event;
  }
  const steps = mergePlanSteps(plannedNodes, shownStatuses);
  const prevPlanSignatureRef = useRef("");
  const sectionRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const apply = () => setReduceMotion(media.matches);
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, []);

  useEffect(() => {
    setShownCount(0);
  }, [planSignature]);

  useEffect(() => {
    if (reduceMotion || shownCount >= graphEvents.length) return;
    const timer = window.setTimeout(() => {
      setShownCount((count) => Math.min(count + 1, graphEvents.length));
    }, GRAPH_STEP_MS);
    return () => window.clearTimeout(timer);
  }, [reduceMotion, shownCount, graphEvents.length, planSignature]);

  useEffect(() => {
    if (planSignature && planSignature !== prevPlanSignatureRef.current) {
      setMinimized(false);
      setPan({ x: 0, y: 0 });
      setUserZoomPct(null);
      setSelectedId(null);
      sectionRef.current?.scrollIntoView({ block: "nearest" });
    }
    prevPlanSignatureRef.current = planSignature;
  }, [planSignature]);

  useEffect(() => {
    if (compactForSigning) setMinimized(true);
  }, [compactForSigning]);

  useEffect(() => {
    if (!selectedId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setSelectedId(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedId]);

  useLayoutEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || minimized) return;
    const updateCanvas = () => {
      const next = { w: canvas.clientWidth, h: canvas.clientHeight };
      setCanvasSize((prev) => (prev.w === next.w && prev.h === next.h ? prev : next));
    };
    updateCanvas();
    const obs = new ResizeObserver(updateCanvas);
    obs.observe(canvas);
    return () => obs.disconnect();
  }, [minimized, graphHeight]);

  const { maxLayer, columns } = buildLayeredColumns(steps);

  useLayoutEffect(() => {
    const root = flowRef.current;
    if (!root || minimized) return;
    const measure = () => {
      const rootRect = root.getBoundingClientRect();
      const scale = root.offsetWidth > 0 ? rootRect.width / root.offsetWidth : 1;
      const boxes = new Map<string, NodeBox>();
      for (const step of steps) {
        const el = nodeRefs.current[step.id];
        if (!el) continue;
        const rect = el.getBoundingClientRect();
        boxes.set(step.id, {
          x: (rect.left - rootRect.left) / scale,
          y: (rect.top - rootRect.top) / scale,
          w: rect.width / scale,
          h: rect.height / scale,
        });
      }

      const incoming = new Map<string, string[]>();
      const outgoing = new Map<string, string[]>();
      for (const step of steps) {
        const parents = step.parents.filter((parentId) => boxes.has(parentId) && boxes.has(step.id));
        if (parents.length === 0) continue;
        incoming.set(step.id, parents);
        for (const parentId of parents) {
          const children = outgoing.get(parentId) ?? [];
          children.push(step.id);
          outgoing.set(parentId, children);
        }
      }

      const next: EdgeEnds[] = [];
      for (const [childId, parents] of incoming) {
        const child = boxes.get(childId);
        if (!child) continue;
        parents.forEach((parentId, index) => {
          const parent = boxes.get(parentId);
          if (!parent) return;
          const siblings = outgoing.get(parentId) ?? [childId];
          const start = anchorPoint(
            parent,
            "right",
            Math.max(0, siblings.indexOf(childId)),
            siblings.length
          );
          const end = anchorPoint(child, "left", index, parents.length);
          next.push({
            key: `${parentId}->${childId}`,
            parentId,
            childId,
            x1: start.x,
            y1: start.y,
            x2: end.x,
            y2: end.y,
          });
        });
      }
      const signature = next
        .map((edge) => `${edge.key}:${edge.x1.toFixed(1)},${edge.y1.toFixed(1)},${edge.x2.toFixed(1)},${edge.y2.toFixed(1)}`)
        .join("|");
      const size = { w: root.offsetWidth, h: root.offsetHeight };
      if (signature !== edgeSigRef.current) {
        edgeSigRef.current = signature;
        setEdgeEnds(next);
      }
      setFlowSize((prev) => (prev.w === size.w && prev.h === size.h ? prev : size));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(root);
    return () => observer.disconnect();
  }, [planSignature, minimized, steps.length]);

  const availW = Math.max(120, canvasSize.w - 48);
  const availH = Math.max(70, canvasSize.h - 44);
  const rawFit =
    flowSize.w > 0 && flowSize.h > 0 && canvasSize.w > 0 && canvasSize.h > 0
      ? Math.min(1, availW / flowSize.w, availH / flowSize.h)
      : 1;
  const fitZoomPct = Math.max(50, Math.min(100, Math.floor(rawFit * 100)));
  const effectiveZoomPct = userZoomPct ?? fitZoomPct;

  useEffect(() => {
    if (!hoveredId) return;
    const el = hoverElRef.current;
    if (!el) return;
    const update = () => setHoverBox(placeNear(el));
    update();
    window.addEventListener("resize", update);
    window.addEventListener("scroll", update, true);
    return () => {
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", update, true);
    };
  }, [hoveredId, pan.x, pan.y, effectiveZoomPct, graphHeight]);

  const handleCanvasPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    panDragRef.current = {
      startX: e.clientX,
      startY: e.clientY,
      origX: pan.x,
      origY: pan.y,
      moved: false,
    };
    setIsPanning(true);
  };

  const handleCanvasPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const drag = panDragRef.current;
    if (!drag) return;
    const dx = e.clientX - drag.startX;
    const dy = e.clientY - drag.startY;
    if (Math.abs(dx) > 4 || Math.abs(dy) > 4) {
      drag.moved = true;
    }
    setPan({
      x: drag.origX + dx,
      y: drag.origY + dy,
    });
  };

  const handleCanvasPointerEnd = (e: PointerEvent<HTMLDivElement>) => {
    if (!panDragRef.current) return;
    if (panDragRef.current.moved) {
      suppressClickRef.current = true;
      window.setTimeout(() => {
        suppressClickRef.current = false;
      }, 0);
    }
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    panDragRef.current = null;
    setIsPanning(false);
  };

  const handleResizerPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    resizeDragRef.current = {
      startY: e.clientY,
      origH: graphHeight,
    };
  };

  const handleResizerPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const drag = resizeDragRef.current;
    if (!drag) return;
    const nextHeight = Math.max(120, Math.min(460, drag.origH + (e.clientY - drag.startY)));
    setGraphHeight(nextHeight);
  };

  const handleResizerPointerEnd = (e: PointerEvent<HTMLDivElement>) => {
    if (!resizeDragRef.current) return;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    resizeDragRef.current = null;
  };

  if (steps.length === 0) {
    return null;
  }

  const layers = Array.from({ length: maxLayer + 1 }, (_, i) => i);
  const stepIndexMap = new Map<string, number>();
  steps.forEach((s, idx) => stepIndexMap.set(s.id, idx));
  const hovered = hoveredId ? steps.find((step) => step.id === hoveredId) ?? null : null;
  const hoveredResult = hovered ? hoverResult(hovered, displayNames) : null;
  const selected = selectedId ? steps.find((step) => step.id === selectedId) ?? null : null;
  const selectedResult = selected ? hoverResult(selected, displayNames) : null;

  return (
    <section
      ref={sectionRef}
      className={minimized ? "kibo-graph-card kibo-graph-card-empty" : "kibo-graph-card"}
      aria-labelledby="plan-heading"
    >
      <div className="kibo-graph-header">
        <h2 id="plan-heading" className="kibo-graph-title">
          The Graph Explorer
        </h2>
        <button
          type="button"
          className="btn btn-primary btn-sm kibo-graph-minimize-btn"
          aria-expanded={!minimized}
          aria-label={minimized ? "Maximize Graph Explorer" : "Minimize Graph Explorer"}
          title={minimized ? "Maximize Graph Explorer" : "Minimize Graph Explorer"}
          onClick={() => setMinimized((prev) => !prev)}
        >
          {minimized ? "↓" : "↑"}
        </button>
      </div>

      {!minimized ? (
        <>
          <div className="kibo-graph-body">
            <div
              ref={canvasRef}
              className={
                isPanning
                  ? "kibo-graph-canvas bg-grid-pattern is-panning"
                  : "kibo-graph-canvas bg-grid-pattern"
              }
              style={{ height: `${graphHeight}px` }}
              role="img"
              aria-label="Planned execution graph"
              onPointerDown={handleCanvasPointerDown}
              onPointerMove={handleCanvasPointerMove}
              onPointerUp={handleCanvasPointerEnd}
              onPointerCancel={handleCanvasPointerEnd}
              onClick={() => {
                if (!suppressClickRef.current && selectedId) {
                  setSelectedId(null);
                }
              }}
            >
              <div
                ref={flowRef}
                className="scs-graph-flow kibo-graph-flow"
                style={{
                  transform: `translate(${pan.x}px, ${pan.y}px) scale(${effectiveZoomPct / 100})`,
                  transformOrigin: "center center",
                }}
              >
                {flowSize.w > 0 ? (
                  <svg
                    className="kibo-dag-edges"
                    width={flowSize.w}
                    height={flowSize.h}
                    aria-hidden="true"
                  >
                    {edgeEnds.map((edge) => {
                      const parent = steps.find((step) => step.id === edge.parentId);
                      const child = steps.find((step) => step.id === edge.childId);
                      const path = edgePath(edge.x1, edge.y1, edge.x2, edge.y2);
                      const style = edgeStroke(
                        parent ? getSemanticCategory(parent) : "waiting",
                        child ? getSemanticCategory(child) : "waiting"
                      );
                      return (
                        <g
                          key={edge.key}
                          className={
                            style.dimmed
                              ? "kibo-dag-edge-group is-dimmed"
                              : style.animated
                                ? "kibo-dag-edge-group is-lit"
                                : "kibo-dag-edge-group"
                          }
                          stroke={style.baseColor}
                          fill={style.baseColor}
                        >
                          <path d={path.d} fill="none" strokeWidth="2" />
                          {style.animated ? (
                            <path
                              className="kibo-dag-edge-flow"
                              d={path.d}
                              fill="none"
                              stroke="#10b981"
                              strokeWidth="2.4"
                              pathLength={1}
                            />
                          ) : null}
                          <path className="kibo-dag-edge-head" d={path.head} stroke="none" />
                        </g>
                      );
                    })}
                  </svg>
                ) : null}

                {layers.map((layerIdx) => {
                  const colSteps = columns.get(layerIdx) ?? [];

                  return (
                    <div key={layerIdx} className="scs-graph-stage">
                      <div className="scs-graph-layer">
                        {colSteps.map((step) => {
                          const semantic = getSemanticCategory(step);
                          const toolName = extractToolName(step.call);
                          const nodeLabel = friendlyToolLabel(toolName, step.type, step.id);
                          const ordinal = (stepIndexMap.get(step.id) ?? 0) + 1;
                          const badgeText = String(ordinal).padStart(2, "0");
                          const subtitleText = cardLiveSubtitle(step, semantic, displayNames);
                          const isSelected = selectedId === step.id;

                          return (
                            <div
                              key={step.id}
                              ref={(el) => {
                                nodeRefs.current[step.id] = el;
                              }}
                              role="button"
                              tabIndex={0}
                              aria-pressed={isSelected}
                              className={
                                isSelected
                                  ? `kibo-dag-node dag-${semantic} is-selected`
                                  : `kibo-dag-node dag-${semantic}`
                              }
                              onClick={(e) => {
                                e.stopPropagation();
                                if (suppressClickRef.current) return;
                                setSelectedId((prev) => (prev === step.id ? null : step.id));
                                setHoveredId(null);
                              }}
                              onKeyDown={(e) => {
                                if (e.key === "Enter" || e.key === " ") {
                                  e.preventDefault();
                                  setSelectedId((prev) => (prev === step.id ? null : step.id));
                                }
                              }}
                              onMouseEnter={(event) => {
                                hoverElRef.current = event.currentTarget;
                                setHoveredId(step.id);
                                setHoverBox(placeNear(event.currentTarget));
                              }}
                              onMouseLeave={(event) => {
                                if (hoverElRef.current === event.currentTarget) hoverElRef.current = null;
                                setHoveredId((current) => (current === step.id ? null : current));
                              }}
                            >
                              <div className="kibo-dag-node-head">
                                <span className="kibo-dag-badge" aria-hidden="true">
                                  {badgeText}
                                </span>
                                <span className="kibo-dag-node-title">{nodeLabel}</span>
                              </div>
                              <span className="kibo-dag-node-sub">{subtitleText}</span>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>

              <div
                className="kibo-graph-overlay-controls"
                aria-label="Graph controls"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => e.stopPropagation()}
              >
                <button
                  type="button"
                  className="kibo-graph-tool-btn"
                  aria-label="Zoom out"
                  title="Zoom out"
                  disabled={effectiveZoomPct <= 50}
                  onClick={() => setUserZoomPct(Math.max(50, effectiveZoomPct - 10))}
                >
                  -
                </button>
                <button
                  type="button"
                  className="kibo-graph-tool-btn"
                  aria-label="Zoom in"
                  title="Zoom in"
                  disabled={effectiveZoomPct >= 150}
                  onClick={() => setUserZoomPct(Math.min(150, effectiveZoomPct + 10))}
                >
                  +
                </button>
                <button
                  type="button"
                  className="kibo-graph-tool-btn kibo-graph-reset-btn"
                  aria-label="Reset view"
                  title="Reset view"
                  onClick={() => {
                    setPan({ x: 0, y: 0 });
                    setUserZoomPct(null);
                  }}
                >
                  <svg
                    width="16"
                    height="16"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M19.8 16.5A9 9 0 1 1 19.4 6.8" />
                    <path d="M19.4 3.5v3.3h-3.3" />
                    <path d="M6.5 12C8 9.5 10 8.5 12 8.5s4 1 5.5 3.5c-1.5 2.5-3.5 3.5-5.5 3.5S8 14.5 6.5 12Z" />
                    <circle cx="12" cy="12" r="1.7" />
                  </svg>
                </button>
              </div>

              {selected ? (
                <aside
                  className="kibo-dag-drawer"
                  aria-label="Node inspector"
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={(e) => e.stopPropagation()}
                >
                  {(() => {
                    const selSemantic = getSemanticCategory(selected);
                    const selStatus = normalizeNodeStatus(selected.progress?.status);
                    const depsText =
                      selected.parents.length > 0 ? describeParents(selected.parents) : "None";
                    return (
                      <>
                        <div className="kibo-dag-drawer-head">
                          <div className="kibo-dag-drawer-title-wrap">
                            <span className="kibo-dag-drawer-title">
                              {friendlyToolLabel(extractToolName(selected.call), selected.type, selected.id)}
                            </span>
                            <span className={`kibo-dag-tip-status status-${selSemantic}`}>
                              {selStatus.label}
                            </span>
                          </div>
                          <button
                            type="button"
                            className="kibo-dag-drawer-close"
                            aria-label="Close inspector"
                            onClick={() => setSelectedId(null)}
                          >
                            ✕
                          </button>
                        </div>

                        <p className="kibo-dag-drawer-desc">
                          {describeStep(selected.type, selected.call, displayNames)}
                        </p>

                        <dl className="kibo-dag-tip-grid">
                          <div className="kibo-dag-tip-row">
                            <dt>Node ID</dt>
                            <dd><code>{selected.id}</code></dd>
                          </div>
                          <div className="kibo-dag-tip-row">
                            <dt>Type</dt>
                            <dd>{describeKind(selected.kind)}</dd>
                          </div>
                          <div className="kibo-dag-tip-row">
                            <dt>Depends on</dt>
                            <dd>{depsText}</dd>
                          </div>
                          <div className="kibo-dag-tip-row">
                            <dt>Call</dt>
                            <dd><code className="kibo-dag-drawer-code">{selected.call}</code></dd>
                          </div>
                        </dl>

                        {selectedResult ? (
                          <div
                            className={
                              selectedResult.isError
                                ? "kibo-dag-tip-output kibo-dag-tip-output-err"
                                : "kibo-dag-tip-output"
                            }
                          >
                            <div className="kibo-dag-tip-output-head">
                              <span>{selectedResult.isError ? "Error" : "Output"}</span>
                              {selectedResult.source ? (
                                <span className="kibo-dag-tip-source">{selectedResult.source}</span>
                              ) : null}
                            </div>
                            <p className="kibo-dag-drawer-result">{selectedResult.text}</p>
                          </div>
                        ) : null}
                      </>
                    );
                  })()}
                </aside>
              ) : null}
            </div>
          </div>

          <div
            className="kibo-graph-resizer"
            role="separator"
            aria-orientation="horizontal"
            aria-label="Drag to resize graph height"
            onPointerDown={handleResizerPointerDown}
            onPointerMove={handleResizerPointerMove}
            onPointerUp={handleResizerPointerEnd}
            onPointerCancel={handleResizerPointerEnd}
          >
            <span className="kibo-graph-resizer-grip" aria-hidden="true" />
          </div>
        </>
      ) : null}

      {hovered && hoverBox && !selected
        ? createPortal(
            (() => {
              const hoveredSemantic = getSemanticCategory(hovered);
              const hoveredStatus = normalizeNodeStatus(hovered.progress?.status);
              const depsText =
                hovered.parents.length > 0
                  ? describeParents(hovered.parents)
                  : "None";
              return (
                <div
                  id="dag-node-tip"
                  role="tooltip"
                  className="kibo-dag-tip"
                  style={{ top: hoverBox.top, left: hoverBox.left }}
                >
                  <div className="kibo-dag-tip-head">
                    <span className="kibo-dag-tip-title">
                      {friendlyToolLabel(extractToolName(hovered.call), hovered.type, hovered.id)}
                    </span>
                    <span className={`kibo-dag-tip-status status-${hoveredSemantic}`}>
                      {hoveredStatus.label}
                    </span>
                  </div>

                  <p className="kibo-dag-tip-call">
                    {describeStep(hovered.type, hovered.call, displayNames)}
                  </p>

                  <dl className="kibo-dag-tip-grid">
                    <div className="kibo-dag-tip-row">
                      <dt>Type</dt>
                      <dd>{describeKind(hovered.kind)}</dd>
                    </div>
                    <div className="kibo-dag-tip-row">
                      <dt>Depends on</dt>
                      <dd>{depsText}</dd>
                    </div>
                  </dl>

                  {hoveredResult ? (
                    <div
                      className={
                        hoveredResult.isError
                          ? "kibo-dag-tip-output kibo-dag-tip-output-err"
                          : "kibo-dag-tip-output"
                      }
                    >
                      <div className="kibo-dag-tip-output-head">
                        <span>{hoveredResult.isError ? "Error" : "Output"}</span>
                        {hoveredResult.source ? (
                          <span className="kibo-dag-tip-source">{hoveredResult.source}</span>
                        ) : null}
                      </div>
                      <p className="kibo-dag-tip-result">{hoveredResult.text}</p>
                    </div>
                  ) : null}
                </div>
              );
            })(),
            document.body
          )
        : null}
    </section>
  );
}
