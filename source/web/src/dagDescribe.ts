/**
 * Plain-English descriptions of planned DAG steps for the Graph Explorer hover card.
 *
 * The page only ever sees masked calls such as `send('me', <amount_1>, <currency_1>)`,
 * so placeholders are described by role ("the requested amount"), never by value.
 */

const PLACEHOLDER_RE = /^<([a-z_]+)_(\d+)>$/;

import { annotateAddressesWithNames, formatAddressWithName, isSigningTool } from "./state";

const PLACEHOLDER_LABELS: Record<string, string> = {
  amount: "the requested amount",
  currency: "the requested token",
  crypto_address: "the given address",
  name: "the contact",
  ens: "the ENS name you typed",
  number: "the number you entered",
  url: "the web address you gave",
  doc: "the attached document",
  paste: "the pasted text",
  option: "the chosen contact",
  email: "the email address",
  phone: "the phone number",
};

const NAMED_STRINGS: Record<string, string> = {
  me: "your wallet",
  yes: "yes",
  no: "no",
  uniswap: "Uniswap",
  uniswap_v2_router: "the Uniswap V2 router",
  uniswap_universal_router: "the Uniswap Universal Router",
  aave: "Aave",
  permit2: "Permit2",
  sushiswap: "SushiSwap",
};

const RESULT_TYPES: Record<string, string> = {
  address: "an address",
  amount: "an amount",
  currency: "a token",
  yes_no: "a yes/no answer",
  text: "information",
};

const OPERATOR_WORDS: Record<string, string> = {
  "+": "plus",
  "-": "minus",
  "*": "times",
  "/": "divided by",
  "^": "to the power of",
  ">": "is more than",
  ">=": "is at least",
  "<": "is less than",
  "<=": "is at most",
  "==": "equals",
  "!=": "does not equal",
};

function unquote(raw: string): string | null {
  const t = raw.trim();
  if (t.length >= 2 && (t[0] === "'" || t[0] === '"') && t[t.length - 1] === t[0]) {
    return t.slice(1, -1);
  }
  return null;
}

/** Split `a, 'b, c', <d>` on top-level commas, keeping quoted text intact. */
function splitArgs(inner: string): string[] {
  const out: string[] = [];
  let cur = "";
  let quote: string | null = null;
  let depth = 0;
  for (const ch of inner) {
    if (quote) {
      cur += ch;
      if (ch === quote) quote = null;
      continue;
    }
    if (ch === "'" || ch === '"') {
      quote = ch;
      cur += ch;
    } else if (ch === "(") {
      depth += 1;
      cur += ch;
    } else if (ch === ")") {
      depth -= 1;
      cur += ch;
    } else if (ch === "," && depth === 0) {
      out.push(cur.trim());
      cur = "";
    } else {
      cur += ch;
    }
  }
  if (cur.trim()) out.push(cur.trim());
  return out;
}

function parseCall(call: string): { tool: string; args: string[] } | null {
  const m = /^\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(([\s\S]*)\)\s*$/.exec(call);
  if (!m) return null;
  return { tool: m[1], args: splitArgs(m[2]) };
}

/** Describe one argument (placeholder, step output, quoted name, or number) in words. */
export function describeArg(
  raw: string | undefined,
  role: "who" | "what" = "what",
  displayNames?: Record<string, string>
): string {
  if (raw === undefined) return "something";
  const t = raw.trim();
  const ph = PLACEHOLDER_RE.exec(t);
  if (ph) {
    const [, kind, idx] = ph;
    if (kind === "output") return `the result of step n${idx}`;
    const base = PLACEHOLDER_LABELS[kind] ?? kind.replace(/_/g, " ");
    return idx === "1" ? base : `${base} (${idx})`;
  }
  const quoted = unquote(t);
  if (quoted !== null) {
    const key = quoted.trim().toLowerCase();
    if (key === "me") return role === "who" ? "your own wallet" : "your wallet";
    if (NAMED_STRINGS[key]) return NAMED_STRINGS[key];
    if (/^0x[0-9a-fA-F]{40}$/.test(quoted.trim())) {
      return formatAddressWithName(quoted.trim(), displayNames);
    }
    return `"${quoted}"`;
  }
  if (/^0x[0-9a-fA-F]{40}$/.test(t)) return formatAddressWithName(t, displayNames);
  return t;
}

/** Power is written `a ^ b` or `a ** b`, with or without spaces (the backend reads ** as ^). */
function spacePowerOperator(expr: string): string {
  return expr.replace(/\s*(\*\*|\^)\s*/g, " ^ ");
}

function describeExpression(expr: string, displayNames?: Record<string, string>): string {
  const parts = spacePowerOperator(expr).trim().split(/\s+/).filter(Boolean);
  return parts.map((p) => OPERATOR_WORDS[p] ?? describeArg(p, "what", displayNames)).join(" ");
}

/** True when a math expression compares (>, <, ==...); the <output_1> placeholders are not comparisons. */
function isComparison(expr: string): boolean {
  return /[<>]=?|[!=]=/.test(expr.replace(/<[A-Za-z_]\w*>/g, "x"));
}

/** Plain-English sentence for a planned step, e.g. "Send the requested amount of the requested token to your own wallet". */
export function describeStep(
  nodeType: string,
  call: string,
  displayNames?: Record<string, string>
): string {
  const parsed = parseCall(call);
  if (!parsed) return annotateAddressesWithNames(call, displayNames);
  const { tool, args } = parsed;
  const a = (i: number, role: "who" | "what" = "what") => describeArg(args[i], role, displayNames);

  if (nodeType === "cond" || (tool === "math" && isComparison(args[0] ?? ""))) {
    return `Check whether ${describeExpression(args[0] ?? "", displayNames)}`;
  }
  if (tool === "math") {
    const expr = args[0] ?? "";
    const pieces = spacePowerOperator(expr).trim().split(/\s+/).filter(Boolean);
    if (pieces.length === 1) return `Use ${describeArg(pieces[0], "what", displayNames)}`;
    return `Calculate ${describeExpression(expr, displayNames)}`;
  }

  switch (tool) {
    case "get_bal":
      return `Check your balance of ${a(0)}`;
    case "get_exchange_Rate":
    case "get_exchange_rate":
      return `Get the exchange rate from ${a(0)} to ${a(1)}`;
    case "check_registry":
      return `Look up ${a(0)} in your contacts`;
    case "allowance":
      return `Check how much of ${a(0)} ${a(2)} may spend from ${a(1)}`;
    case "get_permit2_allowance":
      return `Check the Permit2 allowance of ${a(0)} that ${a(1)} gave ${a(2)}`;
    case "get_permit2_expiry_time":
      return `Check when the Permit2 approval of ${a(0)} from ${a(1)} for ${a(2)} expires`;
    case "list_approvals": {
      const period = unquote(args[0] ?? "") ?? "all";
      const kind = unquote(args[1] ?? "") ?? "all";
      const what =
        kind === "permit" ? "permits" : kind === "permit2" ? "Permit2 approvals and permits" : kind === "approve" ? "approvals" : "approvals and permits";
      const span = period === "all" ? "so far" : args[2] ? `in the last ${describeArg(args[2])} ${period}s` : `in the last ${period}`;
      return `List the ${what} you gave through this app ${span}`;
    }
    case "ask_user": {
      const q = unquote(args[0] ?? "") ?? args[0] ?? "";
      return `Ask you: ${q.replace(/<[a-z_]+_\d+>/g, (m) => describeArg(m))}`;
    }
    case "websearch": {
      const kind = RESULT_TYPES[unquote(args[1] ?? "") ?? ""] ?? "information";
      const desc = unquote(args[2] ?? "");
      const src = unquote(args[0] ?? "");
      const what = desc ?? (src ? src.replace(/<[a-z_]+_\d+>/g, (m) => describeArg(m)) : "the request");
      return `Search the web for ${kind}: ${what}`;
    }
    case "doc_search": {
      const kind = RESULT_TYPES[unquote(args[1] ?? "") ?? ""] ?? "information";
      const desc = unquote(args[2] ?? "");
      if ((args[0] ?? "").trim() === "<doc_0>") {
        return `Look up in the app's own info${desc ? `: ${desc}` : ""}`;
      }
      return `Read ${a(0)} to find ${kind}${desc ? `: ${desc}` : ""}`;
    }
    case "product_info": {
      const desc = unquote(args[0] ?? "");
      return `Look up in the app's own info${desc ? `: ${desc}` : ""}`;
    }
    case "send":
      return `Send ${a(1)} of ${a(2)} to ${a(0, "who")}`;
    case "swap":
      return `Swap ${a(2)} of ${a(0)} for ${a(1)}`;
    case "swap_and_send":
      return `Swap ${a(2)} of ${a(0)} for ${a(1)} and send it to ${a(3, "who")}`;
    case "approve":
      return `Allow ${a(1)} to spend up to ${a(2)} of your ${a(0)}`;
    case "permit":
      return `Sign a permit letting ${a(1)} spend up to ${a(2)} of your ${a(0)}`;
    case "revoke_allowance":
    case "reset_allowance":
      return `Remove the permission for ${a(1)} to spend your ${a(0)}`;
    case "approve_permit2":
      return `Allow Permit2 to spend up to ${a(1)} of your ${a(0)}`;
    case "sign_permit2_permit":
      return `Sign a Permit2 permit letting ${a(1)} spend up to ${a(2)} of your ${a(0)}`;
    case "transferfrom":
      return `Move ${a(3)} of ${a(0)} from ${a(1)} to ${a(2, "who")} using an approval they gave you`;
    case "set_permit2_allowance":
      return `Let ${a(1)} move up to ${a(2)} of your ${a(0)} through Permit2 (it expires after your permit expiry setting)`;
    case "permit2_transferfrom":
      return `Move ${a(3)} of ${a(0)} from ${a(1)} to ${a(2, "who")} through Permit2, using a Permit2 allowance they gave you`;
    default:
      return `${tool.replace(/_/g, " ")}(${args.map((x) => describeArg(x)).join(", ")})`;
  }
}

const KIND_PHRASES: Record<string, string> = {
  read: "reads information",
  compute: "calculation",
  condition: "check",
  sign: "needs your signature",
  tool: "step",
};

export function describeKind(kind: string): string {
  return KIND_PHRASES[kind] ?? kind;
}

export function describeParents(parents: string[]): string {
  if (parents.length === 0) return "Runs first (does not wait for other steps)";
  const list = parents.map((p) => {
    const m = /^n(\d+)$/.exec(p);
    return m ? `step ${m[1]}` : `step ${p}`;
  });
  const joined = list.length === 1 ? list[0] : `${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}`;
  return `Runs after ${joined}`;
}

/**
 * Turn a node's raw output text (e.g. "run abc:n1, status: success, hash: 0x…, receipt: status: success,
 * blockNumber: 3, …") into a short sentence. Returns null when there is nothing worth saying.
 */
export function describeResult(output: string, displayNames?: Record<string, string>, tool?: string): string {
  const text = output.trim();
  const status = /(?:^|[\s,{])"?status"?\s*:\s*"?([a-z_]+)/i.exec(text)?.[1]?.toLowerCase();
  const block = /"?blockNumber"?\s*:\s*"?(\d+)/i.exec(text)?.[1];
  const hasSignature = /"?signature"?\s*:\s*"?0x[0-9a-fA-F]+/.test(text);
  const looksLikeTx =
    Boolean(tool && isSigningTool(tool)) && /"?hash"?\s*:|"?receipt"?\s*:|"?signature"?\s*:/.test(text);

  if (looksLikeTx) {
    if (status === "reverted" || status === "0x0" || /status"?\s*:\s*"?reverted/i.test(text)) {
      return block ? `Reverted in block ${block}.` : "Reverted.";
    }
    if (status === "rejected" || status === "denied") return "Rejected by you.";
    if (status === "failed" || status === "error") return "Failed.";
    if (hasSignature && !/"?hash"?\s*:/.test(text)) return "Signed (nothing sent on chain).";
    if (status === "pending") return "Sent, waiting for confirmation.";
    if (block) return `Confirmed in block ${block}.`;
    return "Sent, waiting for confirmation.";
  }
  if (/^0x[0-9a-fA-F]{40}$/.test(text)) return `Address: ${formatAddressWithName(text, displayNames)}`;
  if (text === "true" || text === "True") return "Yes — the check passed.";
  if (text === "false" || text === "False") return "No — the check did not pass.";
  return annotateAddressesWithNames(text, displayNames);
}

const COMPACT_PLACEHOLDER_LABELS: Record<string, string> = {
  amount: "Amount",
  currency: "Token",
  crypto_address: "Address",
  name: "Contact",
  ens: "ENS",
  number: "Number",
  url: "URL",
  doc: "Document",
  paste: "Pasted text",
  option: "Choice",
};

function compactArg(raw: string | undefined, displayNames?: Record<string, string>): string {
  if (raw === undefined) return "";
  const t = raw.trim();
  const ph = PLACEHOLDER_RE.exec(t);
  if (ph) {
    const [, kind, idx] = ph;
    if (kind === "output") return `Step ${idx}`;
    return COMPACT_PLACEHOLDER_LABELS[kind] ?? kind.replace(/_/g, " ");
  }
  const quoted = unquote(t);
  if (quoted !== null) {
    const q = quoted.trim();
    const key = q.toLowerCase();
    if (key === "me") return "Your Wallet";
    if (NAMED_STRINGS[key]) return NAMED_STRINGS[key];
    if (/^0x[0-9a-fA-F]{40}$/.test(q)) {
      return formatAddressWithName(q, displayNames);
    }
    return q;
  }
  if (/^0x[0-9a-fA-F]{40}$/.test(t)) return formatAddressWithName(t, displayNames);
  return annotateAddressesWithNames(t, displayNames);
}

/** Concise human-readable parameter line for a DAG node card. */
export function describeNodeSummary(
  nodeType: string,
  call: string,
  displayNames?: Record<string, string>
): string {
  const parsed = parseCall(call);
  if (!parsed) return annotateAddressesWithNames(call, displayNames);
  const { tool, args } = parsed;
  const a = (i: number) => compactArg(args[i], displayNames);

  if (nodeType === "cond" || (tool === "math" && isComparison(args[0] ?? ""))) {
    const expr = (args[0] ?? "").trim();
    if (!expr) return "Check condition";
    return expr
      .split(/\s+/)
      .filter(Boolean)
      .map((part) => (/^[<>]=?|[!=]=|[+\-*/]$/.test(part) ? part : compactArg(part, displayNames)))
      .join(" ");
  }

  if (tool === "math") {
    const expr = (args[0] ?? "").trim();
    return expr
      .split(/\s+/)
      .filter(Boolean)
      .map((part) => (/^[+\-*/]$/.test(part) ? part : compactArg(part, displayNames)))
      .join(" ") || "Calculate";
  }

  switch (tool) {
    case "get_bal":
      return `${a(0) || "Wallet"} Wallet`;
    case "get_exchange_Rate":
    case "get_exchange_rate":
      return `${a(0)} → ${a(1)}`;
    case "check_registry":
      return `Contact: ${a(0)}`;
    case "allowance":
    case "get_permit2_allowance":
      return `${a(0)} · ${a(2)}`;
    case "get_permit2_expiry_time":
      return `${a(0)} expiry`;
    case "list_approvals":
      return "Your approvals";
    case "ask_user":
      return "Ask confirmation";
    case "websearch":
      return a(2) || a(0) || "Web search";
    case "doc_search":
      return a(2) || ((args[0] ?? "").trim() === "<doc_0>" ? "App info" : a(0) || "Document");
    case "product_info":
      return a(0) || "App info";
    case "send":
      return `${a(1)} ${a(2)} → ${a(0)}`.trim();
    case "swap":
      return `${a(2)} ${a(0)} → ${a(1)}`.trim();
    case "swap_and_send":
      return `${a(2)} ${a(0)} → ${a(1)} → ${a(3)}`.trim();
    case "approve":
    case "set_permit2_allowance":
      return `${a(1)} · ${a(2)} ${a(0)}`.trim();
    case "permit":
    case "sign_permit2_permit":
      return `Sign · ${a(2)} ${a(0)}`.trim();
    case "revoke_allowance":
    case "reset_allowance":
      return `Revoke ${a(0)} · ${a(1)}`.trim();
    case "approve_permit2":
      return `Permit2 · ${a(1)} ${a(0)}`.trim();
    case "transferfrom":
    case "permit2_transferfrom":
      return `${a(3)} ${a(0)} → ${a(2)}`.trim();
    default: {
      const parts = args.slice(0, 2).map((_, idx) => a(idx)).filter(Boolean);
      return parts.join(" · ") || tool.replace(/_/g, " ");
    }
  }
}
