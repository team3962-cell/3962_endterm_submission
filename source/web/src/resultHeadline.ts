import { extractTxFromText, isSigningTool } from "./state";
import type { DoneRow, RunError } from "./types";

export { isSigningTool };

export interface ResultHeadline {
  /** Plain-language summary of what actually happened (sentence case). */
  text: string;
  /** True when the run or any step failed, reverted, was rejected, or was refused. */
  isProblem: boolean;
}

const SIGNATURE_ONLY_TOOLS = new Set(["permit", "sign_permit2_permit"]);

const CAP_ERROR_CODES = new Set([
  "over_request_cap",
  "over_request_cap_total",
  "over_recipient_cap",
  "no_cap_set",
]);

const USER_CANCELLED_CODES = new Set([
  "denied",
  "rejected",
  "stopped",
  "run_cancelled",
  "cancelled",
  "plan_declined",
  "clarification_cancelled",
  "cloud_declined",
  "search_name_declined",
]);

const REFUSAL_ERROR_CODES = new Set([
  "cloud_declined",
  "cloud_unconfigured",
  "missing_api_key",
  "cloud_reader_unavailable",
  "search_name_declined",
  "unsupported_action",
  "planner_error",
  "ambiguous_prompt",
  "still_unclear",
  "unknown_contact",
  "secret_in_request",
  "injection_blocked",
  "bad_paste_block",
  "document_needs_explanation",
  "unsupported_attachment_type",
  "too_many_attachments",
  "attachment_too_large",
  "pdf_too_many_pages",
  "pdf_no_visible_text",
  "pdf_rejected",
  "pdf_unreadable",
  "approval_timeout",
  "clarification_timeout",
  "bad_clarification",
  "denied",
  "run_cancelled",
  "cancelled",
]);

function isSignatureOnlyTool(tool: string): boolean {
  return SIGNATURE_ONLY_TOOLS.has(tool.trim().toLowerCase());
}

function hasSignatureInOutput(output: string | undefined): boolean {
  if (!output) return false;
  return /"?signature"?\s*:\s*"?0x[0-9a-fA-F]+/i.test(output);
}

type SigningOutcome =
  | "preview"
  | "reverted"
  | "rejected"
  | "refused"
  | "failed"
  | "confirmed"
  | "pending"
  | "signed"
  | "other";

function classifySigningRow(row: DoneRow, runPreview: boolean): SigningOutcome {
  const st = row.status.trim().toLowerCase();
  const tx = row.tx ?? (!row.source ? extractTxFromText(row.output) ?? undefined : undefined);
  const hash = tx?.hash ?? row.txHash;

  if (runPreview || st === "preview") {
    return "preview";
  }
  if (st === "reverted" || tx?.state === "reverted") {
    return "reverted";
  }
  if (st === "denied" || st === "rejected") {
    return "rejected";
  }
  if (st === "refused") {
    return "refused";
  }
  if (st === "failed" || st === "error" || row.error !== undefined) {
    return "failed";
  }
  if (
    tx?.state === "signed" ||
    (!hash && (isSignatureOnlyTool(row.tool) || hasSignatureInOutput(row.output)))
  ) {
    return "signed";
  }
  if (hash && tx?.state === "confirmed") {
    return "confirmed";
  }
  if (tx?.state === "pending" || st === "submitted" || st === "pending" || Boolean(hash)) {
    return "pending";
  }
  return "other";
}

type ErrorKind =
  | "reverted"
  | "pending"
  | "rejected"
  | "stopped"
  | "policy_refused"
  | "refused"
  | "failed";

function classifyErrorKind(error: RunError): ErrorKind {
  if (error.code === "tx_reverted") return "reverted";
  if (error.code === "tx_pending") return "pending";
  if (error.code === "denied" || error.code === "rejected") return "rejected";
  if (USER_CANCELLED_CODES.has(error.code)) return "stopped";
  const mod = error.module ?? "";
  if (CAP_ERROR_CODES.has(error.code) || mod.startsWith("policy")) return "policy_refused";
  if (mod.startsWith("screening") || mod.startsWith("front") || REFUSAL_ERROR_CODES.has(error.code)) {
    return "refused";
  }
  return "failed";
}

function sentenceCase(text: string): string {
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : text;
}

/**
 * Derive an honest, plain-language result headline from what actually happened
 * across the executed rows, preview flag, and run error.
 */
export function deriveResultHeadline({
  executedRows,
  preview = false,
  error = null,
}: {
  executedRows: DoneRow[];
  preview?: boolean;
  error?: RunError | null;
}): ResultHeadline {
  const activeRows = executedRows.filter((row) => {
    const st = row.status.trim().toLowerCase();
    return st !== "stray" && st !== "skipped" && !st.startsWith("skipped");
  });

  const signingRows = activeRows.filter((row) => isSigningTool(row.tool));

  const errorKind = error ? classifyErrorKind(error) : null;

  let confirmed = 0;
  let pending = 0;
  let signed = 0;
  let signedPermits = 0;
  let reverted = 0;
  let rejected = 0;
  let refused = 0;
  let failed = 0;
  let previewed = 0;

  for (const row of signingRows) {
    const outcome = classifySigningRow(row, preview);
    if (outcome === "confirmed") confirmed += 1;
    else if (outcome === "pending") pending += 1;
    else if (outcome === "signed") {
      signed += 1;
      if (isSignatureOnlyTool(row.tool)) signedPermits += 1;
    } else if (outcome === "reverted") reverted += 1;
    else if (outcome === "rejected") rejected += 1;
    else if (outcome === "refused") refused += 1;
    else if (outcome === "failed") failed += 1;
    else if (outcome === "preview") previewed += 1;
  }

  const anyLiveOutcome =
    confirmed > 0 ||
    pending > 0 ||
    signed > 0 ||
    reverted > 0 ||
    rejected > 0 ||
    refused > 0 ||
    failed > 0;

  if ((preview || previewed > 0) && !anyLiveOutcome && !error) {
    return { text: "Preview only, nothing sent", isProblem: false };
  }

  if (signingRows.length === 0) {
    if (errorKind === "reverted") return { text: "Reverted", isProblem: true };
    if (errorKind === "pending") return { text: "Sent, waiting for confirmation", isProblem: true };
    if (errorKind === "rejected") return { text: "Rejected by you", isProblem: true };
    if (errorKind === "stopped") return { text: "Stopped by you", isProblem: true };
    if (errorKind === "policy_refused") return { text: "Refused by policy", isProblem: true };
    if (errorKind === "refused") return { text: "Request refused", isProblem: true };
    if (errorKind === "failed") return { text: "Failed", isProblem: true };

    const anyRowFailed = activeRows.some((row) => {
      const st = row.status.trim().toLowerCase();
      return row.error !== undefined || st === "failed" || st === "error";
    });
    if (anyRowFailed) return { text: "Failed", isProblem: true };
    return { text: "Completed", isProblem: false };
  }

  const clauses: string[] = [];
  if (confirmed > 0) clauses.push(`${confirmed} confirmed`);
  if (pending > 0) clauses.push(`${pending} waiting for confirmation`);
  if (signed > 0) clauses.push(`${signed} signed`);
  if (reverted > 0) clauses.push(`${reverted} reverted`);
  if (rejected > 0) clauses.push(`${rejected} rejected`);
  if (refused > 0) clauses.push(`${refused} refused`);
  if (failed > 0) clauses.push(`${failed} failed`);

  if (errorKind === "reverted" && reverted === 0) clauses.push("reverted");
  else if (errorKind === "pending" && pending === 0) clauses.push("waiting for confirmation");
  else if (errorKind === "rejected" && rejected === 0) clauses.push("rejected by you");
  else if (errorKind === "stopped" && rejected === 0) clauses.push("stopped by you");
  else if (errorKind === "policy_refused" && refused === 0) clauses.push("refused by policy");
  else if (errorKind === "refused" && refused === 0) clauses.push("refused");
  else if (errorKind === "failed" && failed === 0) clauses.push("failed");

  const isProblem =
    reverted > 0 || rejected > 0 || refused > 0 || failed > 0 || error !== null;

  if (clauses.length === 0) {
    return { text: "Completed", isProblem: false };
  }

  if (clauses.length === 1) {
    if (confirmed > 0) {
      return {
        text: confirmed === 1 ? "Transaction confirmed" : `${confirmed} transactions confirmed`,
        isProblem: false,
      };
    }
    if (pending > 0) {
      return {
        text:
          pending === 1
            ? "Sent, waiting for confirmation"
            : `${pending} sent, waiting for confirmation`,
        isProblem,
      };
    }
    if (signed > 0) {
      const allPermits = signedPermits === signed;
      const text = allPermits
        ? signed === 1
          ? "Permit signed, nothing sent on chain"
          : `${signed} permits signed, nothing sent on chain`
        : signed === 1
          ? "Signed, nothing sent on chain"
          : `${signed} signed, nothing sent on chain`;
      return { text, isProblem: false };
    }
    if (reverted > 0 || errorKind === "reverted") {
      return {
        text: reverted > 1 ? `${reverted} transactions reverted` : "Reverted",
        isProblem: true,
      };
    }
    if (rejected > 0 || errorKind === "rejected") {
      return { text: "Rejected by you", isProblem: true };
    }
    if (refused > 0 || errorKind === "policy_refused") {
      return { text: "Refused by policy", isProblem: true };
    }
    if (errorKind === "stopped") {
      return { text: "Stopped by you", isProblem: true };
    }
    if (errorKind === "refused") {
      return { text: "Request refused", isProblem: true };
    }
    return { text: "Failed", isProblem: true };
  }

  return { text: sentenceCase(clauses.join(", ")), isProblem };
}
