import { useEffect, useState } from "react";
import { annotateAddressesWithNames, formatEgressKindLabel } from "../state";
import type { EgressRecord, EgressSummary, RunPhase } from "../types";

export interface WhatLeftPanelProps {
  phase: RunPhase;
  egress: EgressSummary | null;
  runRecord?: Record<string, unknown> | null;
  heading?: string;
  displayNames?: Record<string, string>;
}

function downloadRunRecord(record: Record<string, unknown>) {
  const id = typeof record.id === "string" && record.id.trim() ? record.id.trim() : "run";
  const blob = new Blob([JSON.stringify(record, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `run-record-${id}.json`;
  link.click();
  URL.revokeObjectURL(url);
}

function sourceLabel(source: string | undefined): string | null {
  if (source === "wallet") return "not controlled by this app";
  return null;
}

function isCloudReaderRecord(rec: EgressRecord): boolean {
  return (
    rec.kind === "cloud_model" &&
    (rec.purpose === "reading a document" || rec.purpose === "reading a web page")
  );
}

export function WhatLeftPanel({
  phase,
  egress,
  runRecord,
  heading = "What left this computer",
  displayNames,
}: WhatLeftPanelProps) {
  const [open, setOpen] = useState(false);
  const [showTableModal, setShowTableModal] = useState(false);
  const [expandedRecords, setExpandedRecords] = useState<Record<number, boolean>>({});
  const finished = phase === "done" || phase === "error";
  const recordToSave = runRecord ?? egress?.run_record ?? null;

  useEffect(() => {
    if (!finished) {
      setOpen(false);
      setShowTableModal(false);
      setExpandedRecords({});
    }
  }, [finished]);

  useEffect(() => {
    setExpandedRecords({});
  }, [egress]);

  useEffect(() => {
    if (!showTableModal) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setShowTableModal(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [showTableModal]);

  const records = egress?.records ?? [];
  const hasCloudReader = records.some(isCloudReaderRecord);

  return (
    <section className="card what-left-card" aria-labelledby="what-left-heading">
      <div className="section-header">
        <div className="what-left-title-row">
          <h2 id="what-left-heading">{heading}</h2>
        </div>
        <div className="what-left-actions">
          {finished && recordToSave ? (
            <a
              href={`data:application/json;charset=utf-8,${encodeURIComponent(JSON.stringify(recordToSave, null, 2))}`}
              download={`run-record-${typeof recordToSave.id === "string" ? recordToSave.id : "run"}.json`}
              className="btn btn-secondary what-left-toggle save-run-record-link"
              onClick={(e) => {
                try {
                  downloadRunRecord(recordToSave);
                  e.preventDefault();
                } catch {
                  // Fall back to native data URI download
                }
              }}
            >
              Save run record
            </a>
          ) : null}
          <button
            type="button"
            className="btn btn-secondary what-left-toggle"
            aria-expanded={open}
            aria-controls="what-left-details"
            onClick={() => setOpen((prev) => !prev)}
          >
            {open ? "Hide details" : "Show details"}
          </button>
        </div>
      </div>

      {open ? (
        <div id="what-left-details" className="what-left-details">
          {!finished ? (
            <p className="muted">Outbound records will appear here when the run finishes.</p>
          ) : (
            <>
              {records.length === 0 ? (
                <p className="muted">No outbound requests left this computer during this run.</p>
              ) : (
                <>
                  <div className="what-left-table-toolbar">
                    <button
                      type="button"
                      className="what-left-expand-btn"
                      aria-label="Expand outbound requests table"
                      title="Expand table"
                      onClick={() => setShowTableModal(true)}
                    >
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                        <path
                          d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"
                          stroke="currentColor"
                          strokeWidth="2"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                        />
                      </svg>
                    </button>
                  </div>
                  <div className="what-left-table-wrap">
                  <table className="what-left-table">
                    <thead>
                      <tr>
                        <th>Type</th>
                        <th>Recipient</th>
                      </tr>
                    </thead>
                    <tbody>
                      {records.map((rec, index) => (
                        <tr key={`${rec.kind}-${index}`}>
                          <td className="what-left-type-cell">
                            {formatEgressKindLabel(rec.kind)}
                          </td>
                          <td className="what-left-host-cell">
                            <code>{rec.host}</code>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  </div>
                </>
              )}
            </>
          )}
        </div>
      ) : null}

      {showTableModal ? (
        <div
          className="kibo-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="what-left-modal-title"
          onMouseDown={() => setShowTableModal(false)}
        >
          <div
            className="kibo-json-modal what-left-overlay-modal"
            onMouseDown={(e) => e.stopPropagation()}
          >
            <div className="kibo-json-modal-head">
              <h2 id="what-left-modal-title">{heading}</h2>
              <button
                type="button"
                className="kibo-modal-close-cross"
                aria-label="Close outbound requests table"
                onClick={() => setShowTableModal(false)}
              >
                ✕
              </button>
            </div>
            <div className="kibo-logs-table-wrap what-left-overlay-table-wrap">
              <table className="kibo-logs-table what-left-overlay-table">
                <thead>
                  <tr>
                    <th>Type</th>
                    <th>Recipient</th>
                    <th>What left</th>
                    <th>Payload / Sent</th>
                  </tr>
                </thead>
                <tbody>
                  {records.map((rec, index) => {
                    const isExpanded = Boolean(expandedRecords[index]);
                    const srcPill = sourceLabel(rec.source);
                    const compactSent = rec.sent.replace(/\s+/g, " ").trim();
                    const previewSent =
                      compactSent.length > 72
                        ? `${compactSent.slice(0, 72)}…`
                        : compactSent;

                    return (
                      <tr key={`modal-${rec.kind}-${index}`}>
                        <td className="what-left-overlay-type">
                          {formatEgressKindLabel(rec.kind)}
                        </td>
                        <td className="what-left-overlay-host">
                          <code>{rec.host}</code>
                        </td>
                        <td className="what-left-overlay-disclosed">
                          {rec.disclosed ? (
                            <>
                              {annotateAddressesWithNames(rec.disclosed, displayNames)}
                              {srcPill ? ` (${srcPill})` : ""}
                              {rec.route === "tor" ? (
                                <>
                                  {" "}
                                  <strong>(via Tor)</strong>
                                </>
                              ) : rec.route === "own_ip" ? (
                                <>
                                  {" "}
                                  <strong>(from your own IP)</strong>
                                </>
                              ) : null}
                            </>
                          ) : (
                            "—"
                          )}
                          {isCloudReaderRecord(rec) ? (
                            <p className="what-left-overlay-note">
                              This includes the text of your document or the web page.
                            </p>
                          ) : null}
                          {rec.unlinkable ? (
                            <p className="what-left-overlay-note">
                              Sent unlinkably via {rec.provider ?? "Open Anonymity (OA chat)"}.
                            </p>
                          ) : null}
                        </td>
                        <td className="what-left-overlay-payload">
                          <div className="what-left-payload-row">
                            <code className="what-left-payload-preview">
                              {isExpanded ? "Full payload" : previewSent || "—"}
                            </code>
                            {rec.sent ? (
                              <button
                                type="button"
                                className="btn btn-ghost btn-sm egress-record-toggle"
                                aria-expanded={isExpanded}
                                aria-label={isExpanded ? "Collapse payload" : "Expand payload"}
                                title={isExpanded ? "Collapse payload" : "Expand payload"}
                                onClick={() =>
                                  setExpandedRecords((prev) => ({
                                    ...prev,
                                    [index]: !prev[index],
                                  }))
                                }
                              >
                                {isExpanded ? "▲" : "▼"}
                              </button>
                            ) : null}
                          </div>
                          {isExpanded ? (
                            <div className="what-left-payload-expanded">
                              {rec.truncated ? (
                                <p className="egress-truncated">
                                  Truncated to {rec.sent.length.toLocaleString()} of{" "}
                                  {(rec.original_length ?? rec.sent.length).toLocaleString()} characters.
                                </p>
                              ) : null}
                              <pre className="egress-sent-box" aria-label={`Exact text sent to ${rec.host}`}>
                                <code>{rec.sent}</code>
                              </pre>
                            </div>
                          ) : null}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}
