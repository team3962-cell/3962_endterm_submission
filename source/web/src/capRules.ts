import type { TokenCapPolicy } from "./components/SettingsCenter";

export type CapKind = "perTxCap" | "dailyCap";

export interface SliderFloorInfo {
  /** Effective minimum for the slider (and left bound box). */
  floor: number;
  /** True when auto-approve raised the effective floor above the user's slider minimum. */
  clampedByAutoApprove: boolean;
  /** Effective slider step. */
  step: number;
}

export interface CapRuleError {
  symbol: string;
  message: string;
}

function decimalsOf(n: number): number {
  if (!Number.isFinite(n)) return 0;
  const s = n.toString().toLowerCase();
  const expIdx = s.indexOf("e-");
  if (expIdx !== -1) {
    const exp = Number(s.slice(expIdx + 2));
    const mantissa = s.slice(0, expIdx);
    const dot = mantissa.indexOf(".");
    const frac = dot === -1 ? 0 : mantissa.length - dot - 1;
    return Math.min(12, exp + frac);
  }
  const dot = s.indexOf(".");
  return dot === -1 ? 0 : Math.min(12, s.length - dot - 1);
}

function roundClean(value: number, step: number): number {
  const places = Math.max(decimalsOf(step), decimalsOf(value) > 10 ? decimalsOf(step) : decimalsOf(value));
  const factor = 10 ** Math.min(10, Math.max(0, places));
  return Math.round(value * factor) / factor;
}

/**
 * Smallest slider-reachable cap value strictly greater than autoSignThreshold.
 * Returns 0 when auto-approve is off (<= 0).
 */
export function smallestCapAboveAutoApprove(autoSignThreshold: number, step: number): number {
  if (!Number.isFinite(autoSignThreshold) || autoSignThreshold <= 0) return 0;
  const safeStep = Number.isFinite(step) && step > 0 ? step : 1;
  const k = Math.floor(autoSignThreshold / safeStep + 1e-9) + 1;
  const candidate = roundClean(k * safeStep, safeStep);
  if (candidate > autoSignThreshold) return candidate;
  const fallback = roundClean(autoSignThreshold + safeStep, safeStep);
  return fallback > autoSignThreshold ? fallback : autoSignThreshold + safeStep;
}

/**
 * Compute the effective slider floor for a token's per-request or per-recipient cap.
 * When auto-approve > 0, the floor is max(user slider minimum, smallest value strictly above auto-approve).
 */
export function capFloor(tok: TokenCapPolicy, which: CapKind = "perTxCap"): SliderFloorInfo {
  const rawUserMin = which === "perTxCap" ? tok.minTxSlider : tok.minDailySlider;
  const baseStep = Number.isFinite(tok.step) && tok.step > 0 ? tok.step : 1;
  const userMin =
    rawUserMin !== undefined && Number.isFinite(rawUserMin) && rawUserMin > 0
      ? rawUserMin
      : baseStep;
  const step = Math.min(baseStep, userMin);

  if (!Number.isFinite(tok.autoSignThreshold) || tok.autoSignThreshold <= 0) {
    return { floor: userMin, clampedByAutoApprove: false, step };
  }

  const minAboveAuto = smallestCapAboveAutoApprove(tok.autoSignThreshold, step);
  let floor = Math.max(userMin, minAboveAuto);
  const currentCap = which === "perTxCap" ? tok.perTxCap : tok.dailyCap;
  // If the user explicitly typed a valid cap strictly above auto-approve that sits between
  // auto-approve and the next step grid line, keep the floor at that cap so the value never
  // falls below the slider's min.
  if (currentCap > tok.autoSignThreshold && currentCap < floor) {
    floor = currentCap;
  }

  return {
    floor,
    clampedByAutoApprove: floor > userMin,
    step,
  };
}

/**
 * Check a proposed auto-approve value against a token's currently set caps.
 * Returns an error message if it would be at or above either set cap, or null if allowed.
 */
export function validateAutoApprove(tok: TokenCapPolicy, proposed: number): string | null {
  if (!Number.isFinite(proposed) || proposed < 0) {
    return "Auto-approve must be 0 or a positive number.";
  }
  if (proposed === 0) return null;
  const perTxSet = tok.perTxCap > 0;
  const dailySet = tok.dailyCap > 0;
  const perTxBad = perTxSet && proposed >= tok.perTxCap;
  const dailyBad = dailySet && proposed >= tok.dailyCap;
  if (!perTxBad && !dailyBad) return null;

  if (perTxSet && dailySet) {
    return `Auto-approve must be below both caps (per-request ${tok.perTxCap}, per-recipient ${tok.dailyCap} ${tok.symbol})`;
  }
  if (perTxSet) {
    return `Auto-approve must be below the per-request cap (${tok.perTxCap} ${tok.symbol})`;
  }
  return `Auto-approve must be below the per-recipient cap (${tok.dailyCap} ${tok.symbol})`;
}

/**
 * Check whether a token's current caps and auto-approve amount satisfy the rule:
 * when autoSignThreshold > 0, every set cap (> 0) must be strictly greater than autoSignThreshold.
 */
export function capRuleError(tok: TokenCapPolicy): string | null {
  if (!Number.isFinite(tok.autoSignThreshold) || tok.autoSignThreshold <= 0) return null;
  const perTxSet = tok.perTxCap > 0;
  const dailySet = tok.dailyCap > 0;
  const perTxBad = perTxSet && tok.autoSignThreshold >= tok.perTxCap;
  const dailyBad = dailySet && tok.autoSignThreshold >= tok.dailyCap;
  if (!perTxBad && !dailyBad) return null;

  if (perTxSet && dailySet) {
    return `${tok.symbol}: auto-approve ${tok.autoSignThreshold} must be below the caps (per-request ${tok.perTxCap}, per-recipient ${tok.dailyCap} ${tok.symbol})`;
  }
  if (perTxSet) {
    return `${tok.symbol}: auto-approve ${tok.autoSignThreshold} must be below the per-request cap (${tok.perTxCap} ${tok.symbol})`;
  }
  return `${tok.symbol}: auto-approve ${tok.autoSignThreshold} must be below the per-recipient cap (${tok.dailyCap} ${tok.symbol})`;
}

/** Return all tokens currently violating the caps-above-auto-approve rule. */
export function capRuleErrors(tokens: TokenCapPolicy[]): CapRuleError[] {
  const out: CapRuleError[] = [];
  for (const tok of tokens) {
    const message = capRuleError(tok);
    if (message) {
      out.push({ symbol: tok.symbol, message });
    }
  }
  return out;
}
