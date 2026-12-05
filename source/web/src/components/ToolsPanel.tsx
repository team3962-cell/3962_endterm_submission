import { forwardRef, useImperativeHandle, useState } from "react";
import type { SettingsSectionHandle } from "../bridge";
import type { CloudSetupState, ToolSetupItem } from "../types";
import "./ToolsPanel.css";

export interface ToolsPanelProps {
  setup: CloudSetupState | null;
  disabled: boolean;
}

const TOOL_LABELS: Record<string, string> = {
  send: "Send",
  swap: "Swap",
  swap_and_send: "Swap and send",
  approve: "Approve spending",
  revoke_allowance: "Revoke allowance",
  permit: "Sign permit",
  approve_permit2: "Approve Permit2",
  set_permit2_allowance: "Set Permit2 allowance",
  sign_permit2_permit: "Sign Permit2 permit",
  transferfrom: "Transfer via allowance",
  permit2_transferfrom: "Transfer via Permit2",
  get_bal: "Check balance",
  get_exchange_Rate: "Check exchange rate",
  allowance: "Check allowance",
  get_permit2_allowance: "Check Permit2 allowance",
  get_permit2_expiry_time: "Check Permit2 expiry",
  list_approvals: "List your approvals",
  check_registry: "Check address book",
  doc_search: "Read document",
  product_info: "Read app info",
  websearch: "Search the web",
  math: "Calculate",
  ask_user: "Ask you",
};

const SIGNING_ORDER = [
  "send",
  "swap",
  "swap_and_send",
  "approve",
  "revoke_allowance",
  "permit",
  "approve_permit2",
  "set_permit2_allowance",
  "sign_permit2_permit",
  "transferfrom",
  "permit2_transferfrom",
];

const OTHER_ORDER = [
  "get_bal",
  "get_exchange_Rate",
  "check_registry",
  "doc_search",
  "product_info",
  "websearch",
  "list_approvals",
  "allowance",
  "get_permit2_allowance",
  "get_permit2_expiry_time",
  "math",
  "ask_user",
];

function toolLabel(name: string): string {
  return TOOL_LABELS[name] ?? name.replace(/_/g, " ");
}

function sortTools(list: ToolSetupItem[], order: readonly string[]): ToolSetupItem[] {
  const rank = new Map(order.map((name, idx) => [name, idx]));
  return [...list].sort((a, b) => {
    const ra = rank.get(a.name);
    const rb = rank.get(b.name);
    if (ra !== undefined && rb !== undefined) return ra - rb;
    if (ra !== undefined) return -1;
    if (rb !== undefined) return 1;
    return a.name.localeCompare(b.name);
  });
}

/** Settings -> Tools: enable/disable planner tools with collapsible plain-English explanations. */
export const ToolsPanel = forwardRef<SettingsSectionHandle, ToolsPanelProps>(function ToolsPanel(
  { setup, disabled },
  ref
) {
  const tools = setup?.tools ?? [];
  const [draft, setDraft] = useState<Record<string, boolean> | null>(null);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  const isToolEnabled = (tool: ToolSetupItem): boolean =>
    draft && tool.name in draft ? draft[tool.name] : tool.enabled;

  useImperativeHandle(
    ref,
    () => ({
      collect: () => {
        if (!draft || tools.length === 0) return { changes: [] };
        const turnedOff = tools.filter((t) => t.enabled && !isToolEnabled(t)).map((t) => toolLabel(t.name));
        const turnedOn = tools.filter((t) => !t.enabled && isToolEnabled(t)).map((t) => toolLabel(t.name));
        if (turnedOff.length === 0 && turnedOn.length === 0) {
          return { changes: [] };
        }
        const enabledTools = tools.filter((t) => isToolEnabled(t)).map((t) => t.name);
        const changes: string[] = [];
        if (turnedOff.length > 0) {
          changes.push(`Tools disabled: ${turnedOff.join(", ")}`);
        }
        if (turnedOn.length > 0) {
          changes.push(`Tools enabled: ${turnedOn.join(", ")}`);
        }
        // Turning a signing tool back on widens what the assistant may put up for signing, so it
        // needs the same loosening confirmation as other widening edits (R2-F-1).
        const signingOn = tools.some(
          (t) => !t.enabled && isToolEnabled(t) && SIGNING_ORDER.includes(t.name)
        );
        return {
          setup: { enabledTools },
          changes,
          ...(signingOn ? { loosened: true } : {}),
        };
      },
      reset: () => {
        setDraft(null);
      },
    }),
    [draft, tools]
  );

  const toggleTool = (name: string, nextVal: boolean) => {
    setDraft((prev) => {
      const base = prev ?? Object.fromEntries(tools.map((t) => [t.name, t.enabled]));
      return { ...base, [name]: nextVal };
    });
  };

  const toggleExpanded = (name: string) => {
    setExpanded((prev) => ({ ...prev, [name]: !prev[name] }));
  };

  if (tools.length === 0) {
    return (
      <div className="tools-panel">
        <p className="tools-intro">Connect and unlock the app to view and manage tools.</p>
      </div>
    );
  }

  const enabledCount = tools.filter((t) => isToolEnabled(t)).length;
  const allEnabled = enabledCount === tools.length;

  const enableAll = () => {
    if (disabled || allEnabled) return;
    setDraft(Object.fromEntries(tools.map((t) => [t.name, true])));
  };

  const signingTools = sortTools(
    tools.filter((t) => t.kind === "sign"),
    SIGNING_ORDER
  );
  const otherTools = sortTools(
    tools.filter((t) => t.kind !== "sign"),
    OTHER_ORDER
  );

  const renderToolRow = (tool: ToolSetupItem) => {
    const isOn = isToolEnabled(tool);
    const isOpen = Boolean(expanded[tool.name]);
    const label = toolLabel(tool.name);
    const detailId = `tool-detail-${tool.name}`;

    return (
      <div
        key={tool.name}
        className={`tools-row${isOpen ? " is-open" : ""}${!isOn ? " is-off" : ""}`}
      >
        <div className="tools-row-head">
          <button
            type="button"
            className="tools-row-trigger"
            aria-expanded={isOpen}
            aria-controls={detailId}
            onClick={() => toggleExpanded(tool.name)}
          >
            <svg
              className="tools-chevron"
              viewBox="0 0 16 16"
              fill="none"
              aria-hidden="true"
            >
              <path
                d="M6 3.5L10.5 8L6 12.5"
                stroke="currentColor"
                strokeWidth="1.75"
                strokeLinecap="square"
                strokeLinejoin="miter"
              />
            </svg>
            <span className="tools-label">{label}</span>
          </button>

          <div className="tools-seg" role="radiogroup" aria-label={`${label} enabled`}>
            <button
              type="button"
              role="radio"
              aria-checked={isOn}
              className={`tools-seg-btn${isOn ? " is-on" : ""}`}
              disabled={disabled}
              onClick={() => {
                if (!isOn) toggleTool(tool.name, true);
              }}
            >
              On
            </button>
            <button
              type="button"
              role="radio"
              aria-checked={!isOn}
              className={`tools-seg-btn${!isOn ? " is-off" : ""}`}
              disabled={disabled}
              onClick={() => {
                if (isOn) toggleTool(tool.name, false);
              }}
            >
              Off
            </button>
          </div>
        </div>

        {isOpen ? (
          <div id={detailId} className="tools-row-detail">
            {tool.description ? <p className="tools-row-desc">{tool.description}</p> : null}
            {!isOn ? (
              <p className="tools-row-off-note">
                Turned off — removed from the planner&apos;s prompt once saved.
              </p>
            ) : null}
          </div>
        ) : null}
      </div>
    );
  };

  const renderSection = (title: string, note: string, sectionTools: ToolSetupItem[]) =>
    sectionTools.length > 0 ? (
      <section className="tools-section" aria-label={title}>
        <div className="tools-section-head">
          <h3 className="tools-section-title">{title}</h3>
          <p className="tools-section-note">{note}</p>
        </div>
        <div className="tools-list">{sectionTools.map(renderToolRow)}</div>
      </section>
    ) : null;

  return (
    <div className="tools-panel">
      <div className="tools-head">
        <p className="tools-intro">
          Choose which actions and lookups the assistant can use. Disabled tools are removed from the
          planner&apos;s prompt and blocked from running. Press Save to apply.
        </p>
        <div className="tools-toolbar">
          <span className="tools-count">
            {enabledCount} of {tools.length} enabled
          </span>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={disabled || allEnabled}
            onClick={enableAll}
          >
            Enable all
          </button>
        </div>
      </div>

      {renderSection(
        "Wallet actions",
        "Actions that build a transaction or signature for your wallet.",
        signingTools
      )}

      {renderSection(
        "Lookups & helpers",
        "Read-only checks, document reading, web search, and local math.",
        otherTools
      )}
    </div>
  );
});
