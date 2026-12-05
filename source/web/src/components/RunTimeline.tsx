import { useEffect, useState } from "react";
import { annotateAddressesWithNames, unescapeAngleBrackets } from "../state";
import type { ClarificationTurn, RunPhase } from "../types";
import "./RunTimeline.css";

export interface RunTimelineProps {
  phase: RunPhase;
  lastActivePhase: RunPhase | null;
  manifest: string[];
  plannerModel: string | null;
  complexity: number | null;
  /** What the current stage is waiting for (for example Helios syncing), shown under it. */
  stageNote?: string | null;
  waitingForAnswer?: boolean;
  neutralError?: boolean;
  stopRequested?: boolean;
  requestText?: string;
  clarifications?: ClarificationTurn[];
  displayNames?: Record<string, string>;
}

const STAGE_LABELS: Partial<Record<RunPhase, string>> = {
  submitting: "Submitting request",
  tagging: "Tagging inputs",
  planning: "Planning steps",
  checking: "Checking safety & policy",
  running: "Executing plan",
};

const FADE_DURATION_MS = 150;

interface StageDisplay {
  key: string;
  label: string;
  isError: boolean;
}

export function isSameStage(a: StageDisplay | null, b: StageDisplay | null): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  return a.key === b.key && a.label === b.label && a.isError === b.isError;
}

function resolveTargetStage(
  phase: RunPhase,
  lastActivePhase: RunPhase | null,
  waitingForAnswer: boolean,
  neutralError = false,
  stopRequested = false
): StageDisplay | null {
  if (phase === "idle" || phase === "done") {
    return null;
  }
  if (phase === "error") {
    if (neutralError) {
      return null;
    }
    const failedPhase =
      lastActivePhase && STAGE_LABELS[lastActivePhase] ? lastActivePhase : "tagging";
    return {
      key: `error:${failedPhase}`,
      label: STAGE_LABELS[failedPhase] ?? "Tagging inputs",
      isError: true,
    };
  }
  if (stopRequested) {
    return {
      key: "stopping",
      label: "Stopping…",
      isError: false,
    };
  }
  if (phase === "planning" && waitingForAnswer) {
    return {
      key: "planning:waiting",
      label: "Waiting for your answer…",
      isError: false,
    };
  }
  const baseLabel = STAGE_LABELS[phase];
  if (!baseLabel) {
    return null;
  }
  return {
    key: phase,
    label: `${baseLabel}…`,
    isError: false,
  };
}

function ComputerIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect
        x="3"
        y="4"
        width="18"
        height="12"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinejoin="round"
      />
      <path
        d="M8 20H16M12 16V20"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
      />
    </svg>
  );
}

function ErrorCrossIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <path
        d="M4 4L12 12M12 4L4 12"
        stroke="currentColor"
        strokeWidth="2.2"
        strokeLinecap="round"
      />
    </svg>
  );
}

function ThreeDots() {
  return (
    <span className="kibo-dots-trio">
      <span className="scs-loader-dot" />
      <span className="scs-loader-dot" />
      <span className="scs-loader-dot" />
    </span>
  );
}

export function RunTimeline({
  phase,
  lastActivePhase,
  manifest,
  plannerModel,
  complexity,
  stageNote = null,
  waitingForAnswer = false,
  neutralError = false,
  stopRequested = false,
  clarifications = [],
  displayNames,
}: RunTimelineProps) {
  const targetStage = resolveTargetStage(
    phase,
    lastActivePhase,
    waitingForAnswer,
    neutralError,
    stopRequested
  );
  const [displayedStage, setDisplayedStage] = useState<StageDisplay | null>(targetStage);
  const [fadingOut, setFadingOut] = useState(false);

  const targetKey = targetStage?.key ?? null;
  // While a note explains a wait (Helios syncing), the stage reads "Getting ready", not "Tagging inputs".
  const targetLabel = targetStage
    ? stageNote && !targetStage.isError && targetStage.key !== "stopping"
      ? "Getting ready"
      : targetStage.label
    : null;
  const targetIsError = targetStage?.isError ?? false;

  useEffect(() => {
    const next: StageDisplay | null =
      targetKey && targetLabel ? { key: targetKey, label: targetLabel, isError: targetIsError } : null;

    if (isSameStage(displayedStage, next)) {
      setFadingOut(false);
      return;
    }

    if (next?.isError || next?.key === "stopping") {
      setFadingOut(false);
      setDisplayedStage(next);
      return;
    }

    if (!displayedStage) {
      setFadingOut(false);
      if (next) {
        setDisplayedStage(next);
      }
      return;
    }

    setFadingOut(true);
    const timer = window.setTimeout(() => {
      setDisplayedStage(next);
      setFadingOut(false);
    }, FADE_DURATION_MS);

    return () => window.clearTimeout(timer);
  }, [targetKey, targetLabel, targetIsError, displayedStage]);

  if (phase === "idle" && clarifications.length === 0) {
    return null;
  }

  return (
    <section id="run-panel" className="kibo-timeline-feed scs-timeline-feed" aria-label="Run progress">
      {manifest.length > 0 ? (
        <div className="scs-feed-row">
          <div className="kibo-status-circle scs-status-done" aria-hidden="true">
            <ComputerIcon />
          </div>
          <div className="kibo-feed-pill kibo-feed-pill-block">
            <h3>Attachment manifest</h3>
            <ul className="manifest-list">
              {manifest.map((line, i) => (
                <li key={`${i}-${line.slice(0, 20)}`}>{line}</li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}

      {clarifications.length > 0 ? (
        <div className="scs-feed-row">
          <div className="kibo-status-circle scs-status-done" aria-hidden="true">
            <ComputerIcon />
          </div>
          <div id="run-clarifications" className="kibo-feed-pill kibo-feed-pill-block">
            <ul className="clarification-list">
              {clarifications.map((item, idx) => (
                <li key={`${idx}-${item.answer.slice(0, 16)}`} className="clarification-line">
                  {annotateAddressesWithNames(
                    `You were asked: ${unescapeAngleBrackets(item.question)} You answered: ${unescapeAngleBrackets(item.answer)}`,
                    displayNames
                  )}
                </li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}

      {plannerModel || complexity !== null ? (
        <div className="scs-feed-row">
          <div className="kibo-status-circle scs-status-done" aria-hidden="true">
            <ComputerIcon />
          </div>
          <div className="kibo-feed-pill kibo-feed-pill-block">
            <p className="clarification-request-line">
              {plannerModel === "cloud"
                ? "Planned by the cloud model"
                : plannerModel === "local"
                  ? "Planned by the model on this computer"
                  : "Planner"}
              {complexity !== null ? (
                <span className="planner-complexity">{` · Complexity score ${complexity}`}</span>
              ) : null}
            </p>
          </div>
        </div>
      ) : null}

      {displayedStage ? (
        <div
          key={displayedStage.key}
          className={`scs-feed-row kibo-stage-line kibo-stage-line-enter${
            fadingOut ? " kibo-stage-line-fading" : ""
          }`}
        >
          <div
            className={
              displayedStage.isError
                ? "kibo-status-circle scs-status-error"
                : "kibo-status-circle scs-status-active"
            }
            aria-hidden="true"
          >
            {displayedStage.isError ? <ErrorCrossIcon /> : <ThreeDots />}
          </div>
          <div className="kibo-feed-pill">
            <span className="kibo-feed-pill-label">{displayedStage.label}</span>
            {stageNote && !displayedStage.isError && displayedStage.key !== "stopping" ? (
              <span className="kibo-feed-pill-note">{stageNote}</span>
            ) : null}
          </div>
        </div>
      ) : null}
    </section>
  );
}
