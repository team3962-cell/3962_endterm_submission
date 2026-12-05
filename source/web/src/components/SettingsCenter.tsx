import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { capFloor, capRuleError, validateAutoApprove } from "../capRules";
import { ActivityLog } from "./ActivityLog";
import "./SettingsCenter.css";

export type SettingsCategory = "providers" | "tokens" | "signing" | "tools" | "address_book" | "blocklist" | "ai" | "search" | "wallet" | "password" | "help";

type EditableCapField =
  | "perTxCap"
  | "dailyCap"
  | "minTxSlider"
  | "maxTxSlider"
  | "minDailySlider"
  | "maxDailySlider";

export interface TokenCapPolicy {
  symbol: string;
  name: string;
  address?: string | null;
  decimals?: number;
  builtin?: boolean;
  /** 0 means "not set" (no cap configured yet). */
  perTxCap: number;
  /** 0 means "not set" (no cap configured yet). */
  dailyCap: number;
  minTxSlider?: number;
  maxTxSlider: number;
  minDailySlider?: number;
  maxDailySlider: number;
  step: number;
  autoSignThreshold: number;
}

export const SETTINGS_CATEGORIES: Array<{
  id: SettingsCategory;
  label: string;
  shortLabel: string;
}> = [
  { id: "wallet", label: "Wallet & Bridge", shortLabel: "Wallet" },
  { id: "providers", label: "Providers & Toolchain", shortLabel: "Providers" },
  { id: "tokens", label: "Per-Token Caps", shortLabel: "Token Caps" },
  { id: "signing", label: "Signing & Approvals", shortLabel: "Signing" },
  { id: "tools", label: "Tools", shortLabel: "Tools" },
  { id: "address_book", label: "Address book", shortLabel: "Address book" },
  { id: "blocklist", label: "Blocklist", shortLabel: "Blocklist" },
  { id: "ai", label: "AI Model Engine", shortLabel: "AI Model" },
  { id: "search", label: "Web Search", shortLabel: "Web Search" },
  { id: "password", label: "Reset Password", shortLabel: "Reset Password" },
  { id: "help", label: "Help", shortLabel: "Help" },
];

export const INITIAL_TOKENS: TokenCapPolicy[] = [
  {
    symbol: "ETH",
    name: "Ether",
    perTxCap: 5,
    dailyCap: 15,
    maxTxSlider: 50,
    maxDailySlider: 100,
    step: 0.5,
    autoSignThreshold: 0.25,
  },
  {
    symbol: "USDC",
    name: "USD Coin",
    perTxCap: 5000,
    dailyCap: 15000,
    maxTxSlider: 50000,
    maxDailySlider: 100000,
    step: 250,
    autoSignThreshold: 250,
  },
];

export interface SettingsCenterProps {
  activeCategory: SettingsCategory;
  onSelectCategory: (cat: SettingsCategory) => void;
  tokens: TokenCapPolicy[];
  onUpdateToken: (symbol: string, patch: Partial<TokenCapPolicy>) => void;
  addTokenSlot?: ReactNode;
  onRemoveToken?: (token: TokenCapPolicy) => void;
  removeTokenDisabled?: boolean;
  showLogsModal: boolean;
  onShowLogsModalChange: (open: boolean) => void;
  logs: string[];
  displayNames?: Record<string, string>;
  saveBanner: string | null;
  setupSlot: ReactNode;
  signingSlot?: ReactNode;
  toolsSlot?: ReactNode;
  llamaSlot?: ReactNode;
  webSearchSlot?: ReactNode;
  walletSlot: ReactNode;
  helpSlot?: ReactNode;
  providersSlot?: ReactNode;
  addressBookSlot?: ReactNode;
  blocklistSlot?: ReactNode;
  hideCategoryTabs?: boolean;
  pinConfigured?: boolean | null;
  pinResetDraft?: { oldPin: string; newPin: string; confirmPin: string };
  onPinResetDraftChange?: (patch: Partial<{ oldPin: string; newPin: string; confirmPin: string }>) => void;
  onSubmitPinReset?: () => void;
}

export function SettingsCenter({
  activeCategory,
  onSelectCategory,
  tokens,
  onUpdateToken,
  addTokenSlot,
  onRemoveToken,
  removeTokenDisabled = false,
  showLogsModal,
  onShowLogsModalChange,
  logs,
  displayNames,
  saveBanner,
  setupSlot,
  signingSlot,
  toolsSlot,
  llamaSlot,
  webSearchSlot,
  walletSlot,
  helpSlot,
  providersSlot,
  addressBookSlot,
  blocklistSlot,
  hideCategoryTabs = false,
  pinConfigured = null,
  pinResetDraft = { oldPin: "", newPin: "", confirmPin: "" },
  onPinResetDraftChange,
  onSubmitPinReset,
}: SettingsCenterProps) {
  const [confirmRemoveSymbol, setConfirmRemoveSymbol] = useState<string | null>(null);
  const [editingField, setEditingField] = useState<{
    key: string;
    value: string;
  } | null>(null);
  const [sliderErrors, setSliderErrors] = useState<Record<string, string>>({});
  const [autoDrafts, setAutoDrafts] = useState<Record<string, string>>({});
  const [autoErrors, setAutoErrors] = useState<Record<string, string>>({});
  // A save error is shown only in the banner at the top, so bring it into view when it appears.
  const saveBannerRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (saveBanner?.startsWith("Not saved")) {
      saveBannerRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  }, [saveBanner]);

  const clearSliderError = (symbol: string, field: "perTxCap" | "dailyCap") => {
    const key = `${symbol}:${field}`;
    setSliderErrors((prev) => {
      if (!(key in prev)) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });
  };

  const clearTokenSliderErrors = (symbol: string) => {
    setSliderErrors((prev) => {
      const k1 = `${symbol}:perTxCap`;
      const k2 = `${symbol}:dailyCap`;
      if (!(k1 in prev) && !(k2 in prev)) return prev;
      const next = { ...prev };
      delete next[k1];
      delete next[k2];
      return next;
    });
  };

  const commitAutoApprove = (tok: TokenCapPolicy) => {
    if (!Object.prototype.hasOwnProperty.call(autoDrafts, tok.symbol)) return;
    const raw = autoDrafts[tok.symbol];
    setAutoDrafts((prev) => {
      const next = { ...prev };
      delete next[tok.symbol];
      return next;
    });
    const trimmed = raw.trim();
    const parsed = trimmed === "" ? 0 : Number(trimmed);
    const err = validateAutoApprove(tok, parsed);
    if (err) {
      setAutoErrors((prev) => ({ ...prev, [tok.symbol]: err }));
      return;
    }
    setAutoErrors((prev) => {
      if (!(tok.symbol in prev)) return prev;
      const next = { ...prev };
      delete next[tok.symbol];
      return next;
    });
    clearTokenSliderErrors(tok.symbol);
    onUpdateToken(tok.symbol, { autoSignThreshold: parsed });
  };

  const [showOldPin, setShowOldPin] = useState(false);
  const [showNewPin, setShowNewPin] = useState(false);
  const [showConfirmPin, setShowConfirmPin] = useState(false);

  const handleResetPasswordSubmit = (e: FormEvent) => {
    e.preventDefault();
    onSubmitPinReset?.();
  };

  const renderEyeIcon = (visible: boolean) => (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      {visible ? (
        <>
          <path
            d="M3 3l18 18M10.58 10.58a2 2 0 0 0 2.83 2.83"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
          />
          <path
            d="M9.88 5.09A10.94 10.94 0 0 1 12 4.91c5.52 0 9.5 4.5 10.5 7.09a12.3 12.3 0 0 1-3.16 4.44M6.61 6.61A12.3 12.3 0 0 0 1.5 12c1 2.59 4.98 7.09 10.5 7.09 1.68 0 3.25-.42 4.61-1.1"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </>
      ) : (
        <>
          <path
            d="M1.5 12C2.5 9.41 6.48 4.91 12 4.91S21.5 9.41 22.5 12c-1 2.59-4.98 7.09-10.5 7.09S2.5 14.59 1.5 12Z"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinejoin="round"
          />
          <circle cx="12" cy="12" r="3" stroke="currentColor" strokeWidth="2" />
        </>
      )}
    </svg>
  );

  const startInlineEdit = (key: string, currentValue: number) => {
    setSliderErrors((prev) => {
      if (!(key in prev)) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });
    setEditingField({ key, value: currentValue > 0 ? String(currentValue) : "" });
  };

  const commitInlineEdit = (
    symbol: string,
    field: EditableCapField,
    tok: TokenCapPolicy
  ) => {
    if (!editingField) return;
    const parsed = Number(editingField.value);
    setEditingField(null);
    if (!Number.isFinite(parsed) || parsed <= 0) return;
    if (field === "perTxCap") {
      if (tok.autoSignThreshold > 0 && parsed <= tok.autoSignThreshold) {
        setSliderErrors((prev) => ({
          ...prev,
          [`${symbol}:perTxCap`]: `Must be more than the auto-approve amount (${tok.autoSignThreshold} ${tok.symbol})`,
        }));
        return;
      }
      clearSliderError(symbol, "perTxCap");
      onUpdateToken(symbol, {
        perTxCap: parsed,
        ...(parsed > tok.maxTxSlider ? { maxTxSlider: parsed } : {}),
      });
    } else if (field === "dailyCap") {
      if (tok.autoSignThreshold > 0 && parsed <= tok.autoSignThreshold) {
        setSliderErrors((prev) => ({
          ...prev,
          [`${symbol}:dailyCap`]: `Must be more than the auto-approve amount (${tok.autoSignThreshold} ${tok.symbol})`,
        }));
        return;
      }
      clearSliderError(symbol, "dailyCap");
      onUpdateToken(symbol, {
        dailyCap: parsed,
        ...(parsed > tok.maxDailySlider ? { maxDailySlider: parsed } : {}),
      });
    } else if (field === "minTxSlider") {
      const nextMin = Math.min(parsed, tok.maxTxSlider);
      onUpdateToken(symbol, {
        minTxSlider: nextMin,
        ...(tok.perTxCap > 0 && tok.perTxCap < nextMin ? { perTxCap: nextMin } : {}),
      });
    } else if (field === "maxTxSlider") {
      const minTx =
        tok.perTxCap > 0 ? capFloor(tok, "perTxCap").floor : (tok.minTxSlider ?? tok.step);
      const nextMax = Math.max(minTx, parsed);
      onUpdateToken(symbol, {
        maxTxSlider: nextMax,
        ...(tok.perTxCap > nextMax ? { perTxCap: nextMax } : {}),
      });
    } else if (field === "minDailySlider") {
      const nextMin = Math.min(parsed, tok.maxDailySlider);
      onUpdateToken(symbol, {
        minDailySlider: nextMin,
        ...(tok.dailyCap > 0 && tok.dailyCap < nextMin ? { dailyCap: nextMin } : {}),
      });
    } else if (field === "maxDailySlider") {
      const minDaily =
        tok.dailyCap > 0 ? capFloor(tok, "dailyCap").floor : (tok.minDailySlider ?? tok.step);
      const nextMax = Math.max(minDaily, parsed);
      onUpdateToken(symbol, {
        maxDailySlider: nextMax,
        ...(tok.dailyCap > nextMax ? { dailyCap: nextMax } : {}),
      });
    }
  };

  const renderEditableCap = (
    tok: TokenCapPolicy,
    field: EditableCapField,
    value: number,
    options: {
      min: number;
      ariaLabel: string;
      title: string;
      displayText: string;
      isMax?: boolean;
      isUnset?: boolean;
    }
  ) => {
    const fieldKey = `${tok.symbol}:${field}`;
    const boxClass = [
      "kibo-editable-cap",
      "kibo-cap-box",
      options.isMax ? "kibo-cap-box-max" : "",
      options.isUnset ? "kibo-cap-box-unset" : "",
    ]
      .filter(Boolean)
      .join(" ");

    if (editingField?.key === fieldKey) {
      return (
        <input
          type="number"
          className={
            options.isMax
              ? "kibo-inline-cap-input kibo-inline-max-input"
              : "kibo-inline-cap-input"
          }
          aria-label={options.ariaLabel}
          min={options.min}
          step="any"
          autoFocus
          value={editingField.value}
          onChange={(e) =>
            setEditingField({ key: editingField.key, value: e.target.value })
          }
          onBlur={() => commitInlineEdit(tok.symbol, field, tok)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              commitInlineEdit(tok.symbol, field, tok);
            } else if (e.key === "Escape") {
              e.stopPropagation();
              setEditingField(null);
            }
          }}
        />
      );
    }

    return (
      <span
        role="button"
        tabIndex={0}
        className={boxClass}
        title={options.title}
        aria-label={options.ariaLabel}
        onDoubleClick={() => startInlineEdit(fieldKey, value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            startInlineEdit(fieldKey, value);
          }
        }}
      >
        {options.displayText}
      </span>
    );
  };

  const showModule = (cat: SettingsCategory) => activeCategory === cat;

  const activeCategoryObj =
    SETTINGS_CATEGORIES.find((c) => c.id === activeCategory) ?? SETTINGS_CATEGORIES[0];

  return (
    <div className="kibo-settings-center">
      <h1 className="kibo-settings-title">{activeCategoryObj.label}</h1>

      {saveBanner ? (
        <div
          ref={saveBannerRef}
          className={
            saveBanner.startsWith("Not saved")
              ? "kibo-save-banner kibo-save-banner-error"
              : "kibo-save-banner"
          }
          role="status"
          aria-live="polite"
        >
          {saveBanner}
        </div>
      ) : null}

      {!hideCategoryTabs ? (
        <div className="kibo-cat-tabs" role="tablist" aria-label="Settings modules">
          {SETTINGS_CATEGORIES.map((cat) => (
            <button
              key={cat.id}
              type="button"
              role="tab"
              aria-selected={activeCategory === cat.id}
              className={
                activeCategory === cat.id
                  ? "kibo-cat-tab kibo-cat-tab-active"
                  : "kibo-cat-tab"
              }
              onClick={() => onSelectCategory(cat.id)}
            >
              {cat.label}
            </button>
          ))}
        </div>
      ) : null}

      <div className="kibo-modules-stack">
        {providersSlot ? (
          <section
            className="kibo-module-card"
            aria-label="Providers and Toolchain"
            hidden={!showModule("providers")}
          >
            <div className="kibo-embedded-slot">{providersSlot}</div>
          </section>
        ) : null}
        <section
          className="kibo-module-card"
          aria-label="Wallet and Bridge"
          hidden={!showModule("wallet")}
        >
          <div className="kibo-embedded-slot">{walletSlot}</div>
        </section>

        <section
          className="kibo-module-card"
          aria-label="Reset Password"
          hidden={!showModule("password")}
        >
          {pinConfigured && onPinResetDraftChange ? (
            <form className="kibo-pin-reset-card" onSubmit={handleResetPasswordSubmit}>
              <div className="kibo-pin-reset-fields">
                <div className="kibo-pin-reset-row">
                  <label htmlFor="reset-old-pin">Old password</label>
                  <div className="kibo-pin-field-wrap">
                    <input
                      id="reset-old-pin"
                      type={showOldPin ? "text" : "password"}
                      inputMode="numeric"
                      maxLength={6}
                      autoComplete="current-password"
                      placeholder="6-digit old password"
                      value={pinResetDraft.oldPin}
                      onChange={(e) => {
                        onPinResetDraftChange({
                          oldPin: e.target.value.replace(/[^0-9]/g, "").slice(0, 6),
                        });
                      }}
                    />
                    <button
                      type="button"
                      className="kibo-pin-eye-btn"
                      aria-label={showOldPin ? "Hide old password" : "Show old password"}
                      title={showOldPin ? "Hide password" : "Show password"}
                      onClick={() => setShowOldPin((v) => !v)}
                    >
                      {renderEyeIcon(showOldPin)}
                    </button>
                  </div>
                </div>

                <div className="kibo-pin-reset-row">
                  <label htmlFor="reset-new-pin">New password</label>
                  <div className="kibo-pin-field-wrap">
                    <input
                      id="reset-new-pin"
                      type={showNewPin ? "text" : "password"}
                      inputMode="numeric"
                      maxLength={6}
                      autoComplete="new-password"
                      placeholder="6-digit new password"
                      value={pinResetDraft.newPin}
                      onChange={(e) => {
                        onPinResetDraftChange({
                          newPin: e.target.value.replace(/[^0-9]/g, "").slice(0, 6),
                        });
                      }}
                    />
                    <button
                      type="button"
                      className="kibo-pin-eye-btn"
                      aria-label={showNewPin ? "Hide new password" : "Show new password"}
                      title={showNewPin ? "Hide password" : "Show password"}
                      onClick={() => setShowNewPin((v) => !v)}
                    >
                      {renderEyeIcon(showNewPin)}
                    </button>
                  </div>
                </div>

                <div className="kibo-pin-reset-row">
                  <label htmlFor="reset-confirm-pin">Re-enter new password</label>
                  <div className="kibo-pin-field-wrap">
                    <input
                      id="reset-confirm-pin"
                      type={showConfirmPin ? "text" : "password"}
                      inputMode="numeric"
                      maxLength={6}
                      autoComplete="new-password"
                      placeholder="Re-enter 6-digit new password"
                      value={pinResetDraft.confirmPin}
                      onChange={(e) => {
                        onPinResetDraftChange({
                          confirmPin: e.target.value.replace(/[^0-9]/g, "").slice(0, 6),
                        });
                      }}
                    />
                    <button
                      type="button"
                      className="kibo-pin-eye-btn"
                      aria-label={showConfirmPin ? "Hide re-entered password" : "Show re-entered password"}
                      title={showConfirmPin ? "Hide password" : "Show password"}
                      onClick={() => setShowConfirmPin((v) => !v)}
                    >
                      {renderEyeIcon(showConfirmPin)}
                    </button>
                  </div>
                </div>
              </div>
            </form>
          ) : (
            <p className="kibo-pin-reset-desc">No password is set up yet.</p>
          )}
        </section>

        <section
          className="kibo-module-card"
          aria-label="Help"
          hidden={!showModule("help")}
        >
          {helpSlot ? <div className="kibo-embedded-slot">{helpSlot}</div> : null}
        </section>

        <section
          className="kibo-module-card"
          aria-label="Per-Token Caps"
          hidden={!showModule("tokens")}
        >
            {addTokenSlot ? <div className="kibo-embedded-slot">{addTokenSlot}</div> : null}

            <div className="kibo-token-grid">
              {tokens.map((tok) => {
                const slug = tok.symbol.toLowerCase();
                const isAdded = tok.builtin === false;
                const noCapSet = tok.perTxCap <= 0 || tok.dailyCap <= 0;
                const confirmingRemove = confirmRemoveSymbol === tok.symbol;
                const txFloorInfo = capFloor(tok, "perTxCap");
                const dailyFloorInfo = capFloor(tok, "dailyCap");
                const txSet = tok.perTxCap > 0;
                const dailySet = tok.dailyCap > 0;
                const txSliderMin = txSet ? txFloorInfo.floor : 0;
                const txSliderMax = Math.max(tok.maxTxSlider, txSliderMin);
                const txSliderStep = txFloorInfo.step;
                const txSliderValue = txSet
                  ? Math.min(Math.max(txSliderMin, tok.perTxCap), txSliderMax)
                  : 0;
                const dailySliderMin = dailySet ? dailyFloorInfo.floor : 0;
                const dailySliderMax = Math.max(tok.maxDailySlider, dailySliderMin);
                const dailySliderStep = dailyFloorInfo.step;
                const dailySliderValue = dailySet
                  ? Math.min(Math.max(dailySliderMin, tok.dailyCap), dailySliderMax)
                  : 0;
                const txLeftBound = txSet ? txFloorInfo.floor : (tok.minTxSlider ?? tok.step);
                const dailyLeftBound = dailySet ? dailyFloorInfo.floor : (tok.minDailySlider ?? tok.step);
                const txSliderError = sliderErrors[`${tok.symbol}:perTxCap`] ?? null;
                const dailySliderError = sliderErrors[`${tok.symbol}:dailyCap`] ?? null;
                const loadedRuleError = capRuleError(tok);
                const hasAutoDraft = Object.prototype.hasOwnProperty.call(autoDrafts, tok.symbol);
                const autoDisplayValue = hasAutoDraft
                  ? autoDrafts[tok.symbol]
                  : String(tok.autoSignThreshold);
                const autoFieldError = autoErrors[tok.symbol] ?? null;
                return (
                  <div key={tok.symbol} className="kibo-token-card">
                    <div className="kibo-token-top">
                      <div className="kibo-token-title-group">
                        <span className="kibo-token-symbol">{tok.symbol}</span>
                        <span className="kibo-token-name">{tok.name}</span>
                        {isAdded ? (
                          <span className="kibo-token-added-badge">added</span>
                        ) : null}
                      </div>
                      {isAdded && tok.address && onRemoveToken ? (
                        <button
                          type="button"
                          className="kibo-token-remove-btn"
                          aria-label={`Remove ${tok.symbol}`}
                          title={`Remove ${tok.symbol}`}
                          disabled={removeTokenDisabled}
                          onClick={() =>
                            setConfirmRemoveSymbol((prev) =>
                              prev === tok.symbol ? null : tok.symbol
                            )
                          }
                        >
                          <svg
                            width="15"
                            height="15"
                            viewBox="0 0 24 24"
                            fill="none"
                            aria-hidden="true"
                          >
                            <path
                              d="M3 6h18M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2m2 0v14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V6h12Z"
                              stroke="currentColor"
                              strokeWidth="2"
                              strokeLinecap="round"
                              strokeLinejoin="round"
                            />
                            <path
                              d="M10 11v6M14 11v6"
                              stroke="currentColor"
                              strokeWidth="2"
                              strokeLinecap="round"
                            />
                          </svg>
                        </button>
                      ) : null}
                    </div>

                    {confirmingRemove && onRemoveToken ? (
                      <div className="kibo-token-remove-confirm" role="alertdialog" aria-label={`Remove ${tok.symbol}`}>
                        <span>Remove {tok.symbol} from this network?</span>
                        <div className="kibo-token-remove-confirm-actions">
                          <button
                            type="button"
                            className="btn btn-danger btn-sm"
                            disabled={removeTokenDisabled}
                            onClick={() => {
                              setConfirmRemoveSymbol(null);
                              onRemoveToken(tok);
                            }}
                          >
                            Remove
                          </button>
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm"
                            onClick={() => setConfirmRemoveSymbol(null)}
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    ) : null}

                    {noCapSet ? (
                      <p className="kibo-token-nocap-hint">
                        Set a cap before using this token
                      </p>
                    ) : null}

                    {loadedRuleError ? (
                      <p className="kibo-token-rule-warn" role="alert">
                        {loadedRuleError}
                      </p>
                    ) : null}

                    <div className="kibo-slider-row">
                      <div className="kibo-slider-labels">
                        <span>Per-Request Cap</span>
                        {renderEditableCap(tok, "perTxCap", tok.perTxCap, {
                          min: 0.000001,
                          ariaLabel: `Edit per-request cap for ${tok.symbol}`,
                          title: "Double-click to enter a custom value",
                          displayText:
                            tok.perTxCap > 0 ? `${tok.perTxCap} ${tok.symbol}` : "not set",
                          isUnset: tok.perTxCap <= 0,
                        })}
                      </div>
                      <input
                        key={`${slug}-tx-${txSliderMin}-${txSliderMax}-${txSliderStep}`}
                        id={`cap-per-request-${slug}`}
                        name={`capPerRequest_${slug}`}
                        type="range"
                        className="kibo-range"
                        min={txSliderMin}
                        max={txSliderMax}
                        step={txSliderStep}
                        value={txSliderValue}
                        onChange={(e) => {
                          const nextVal = Number(e.target.value);
                          if (nextVal > 0) {
                            const safeVal =
                              tok.autoSignThreshold > 0 && nextVal <= tok.autoSignThreshold
                                ? txFloorInfo.floor
                                : nextVal;
                            clearSliderError(tok.symbol, "perTxCap");
                            onUpdateToken(tok.symbol, {
                              perTxCap: safeVal,
                            });
                          }
                        }}
                      />
                      <div className="kibo-slider-bounds">
                        {renderEditableCap(tok, "minTxSlider", tok.minTxSlider ?? tok.step, {
                          min: 0.000001,
                          ariaLabel: `Edit per-request slider minimum for ${tok.symbol}`,
                          title:
                            txSet && txFloorInfo.clampedByAutoApprove
                              ? "Lowest allowed: above the auto-approve amount (double-click to edit slider minimum)"
                              : "Double-click to edit slider minimum",
                          displayText: `${txLeftBound} ${tok.symbol}`,
                          isMax: true,
                        })}
                        {renderEditableCap(tok, "maxTxSlider", tok.maxTxSlider, {
                          min: txLeftBound,
                          ariaLabel: `Edit per-request slider maximum for ${tok.symbol}`,
                          title: "Double-click to edit slider maximum",
                          displayText: `${tok.maxTxSlider} ${tok.symbol}`,
                          isMax: true,
                        })}
                      </div>
                      {txSliderError ? (
                        <p className="kibo-cap-field-error" role="alert">
                          {txSliderError}
                        </p>
                      ) : null}
                    </div>

                    <div className="kibo-slider-row">
                      <div className="kibo-slider-labels">
                        <span>Per-Recipient Cap</span>
                        {renderEditableCap(tok, "dailyCap", tok.dailyCap, {
                          min: 0.000001,
                          ariaLabel: `Edit per-recipient cap for ${tok.symbol}`,
                          title: "Double-click to enter a custom value",
                          displayText:
                            tok.dailyCap > 0 ? `${tok.dailyCap} ${tok.symbol}` : "not set",
                          isUnset: tok.dailyCap <= 0,
                        })}
                      </div>
                      <input
                        key={`${slug}-daily-${dailySliderMin}-${dailySliderMax}-${dailySliderStep}`}
                        id={`cap-per-recipient-${slug}`}
                        name={`capPerRecipient_${slug}`}
                        type="range"
                        className="kibo-range"
                        min={dailySliderMin}
                        max={dailySliderMax}
                        step={dailySliderStep}
                        value={dailySliderValue}
                        onChange={(e) => {
                          const nextVal = Number(e.target.value);
                          if (nextVal > 0) {
                            const safeVal =
                              tok.autoSignThreshold > 0 && nextVal <= tok.autoSignThreshold
                                ? dailyFloorInfo.floor
                                : nextVal;
                            clearSliderError(tok.symbol, "dailyCap");
                            onUpdateToken(tok.symbol, {
                              dailyCap: safeVal,
                            });
                          }
                        }}
                      />
                      <div className="kibo-slider-bounds">
                        {renderEditableCap(tok, "minDailySlider", tok.minDailySlider ?? tok.step, {
                          min: 0.000001,
                          ariaLabel: `Edit per-recipient slider minimum for ${tok.symbol}`,
                          title:
                            dailySet && dailyFloorInfo.clampedByAutoApprove
                              ? "Lowest allowed: above the auto-approve amount (double-click to edit slider minimum)"
                              : "Double-click to edit slider minimum",
                          displayText: `${dailyLeftBound} ${tok.symbol}`,
                          isMax: true,
                        })}
                        {renderEditableCap(tok, "maxDailySlider", tok.maxDailySlider, {
                          min: dailyLeftBound,
                          ariaLabel: `Edit per-recipient slider maximum for ${tok.symbol}`,
                          title: "Double-click to edit slider maximum",
                          displayText: `${tok.maxDailySlider} ${tok.symbol}`,
                          isMax: true,
                        })}
                      </div>
                      {dailySliderError ? (
                        <p className="kibo-cap-field-error" role="alert">
                          {dailySliderError}
                        </p>
                      ) : null}
                    </div>

                    <div className="kibo-token-footer">
                      <label className="kibo-compact-field">
                        <span>Auto-approve ≤</span>
                        <input
                          id={`cap-auto-approve-${slug}`}
                          name={`capAutoApprove_${slug}`}
                          type="number"
                          min={0}
                          step="any"
                          className={
                            autoFieldError || loadedRuleError ? "kibo-auto-input-error" : undefined
                          }
                          aria-invalid={Boolean(autoFieldError || loadedRuleError)}
                          value={autoDisplayValue}
                          onChange={(e) => {
                            const nextText = e.target.value;
                            setAutoDrafts((prev) => ({ ...prev, [tok.symbol]: nextText }));
                            setAutoErrors((prev) => {
                              if (!(tok.symbol in prev)) return prev;
                              const next = { ...prev };
                              delete next[tok.symbol];
                              return next;
                            });
                          }}
                          onBlur={() => commitAutoApprove(tok)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              commitAutoApprove(tok);
                            } else if (e.key === "Escape") {
                              e.stopPropagation();
                              setAutoDrafts((prev) => {
                                if (!(tok.symbol in prev)) return prev;
                                const next = { ...prev };
                                delete next[tok.symbol];
                                return next;
                              });
                              setAutoErrors((prev) => {
                                if (!(tok.symbol in prev)) return prev;
                                const next = { ...prev };
                                delete next[tok.symbol];
                                return next;
                              });
                            }
                          }}
                        />
                      </label>
                      {autoFieldError ? (
                        <p className="kibo-cap-field-error" role="alert">
                          {autoFieldError}
                        </p>
                      ) : null}
                    </div>
                  </div>
                );
              })}
            </div>
            <p className="kibo-caps-hint">Click a value to change it.</p>
          </section>

        {signingSlot ? (
          <section
            className="kibo-module-card"
            aria-label="Signing and Approvals"
            hidden={!showModule("signing")}
          >
            <div className="kibo-embedded-slot">{signingSlot}</div>
          </section>
        ) : null}

        {toolsSlot ? (
          <section
            className="kibo-module-card"
            aria-label="Tools"
            hidden={!showModule("tools")}
          >
            <div className="kibo-embedded-slot">{toolsSlot}</div>
          </section>
        ) : null}

        <section
          className="kibo-module-card"
          aria-label="AI Model Engine"
          hidden={!showModule("ai")}
        >
          {llamaSlot ? <div className="kibo-embedded-slot">{llamaSlot}</div> : null}

          <div className="kibo-embedded-slot">{setupSlot}</div>
        </section>

        {webSearchSlot ? (
          <section
            className="kibo-module-card"
            aria-label="Web Search"
            hidden={!showModule("search")}
          >
            <div className="kibo-embedded-slot">{webSearchSlot}</div>
          </section>
        ) : null}

        {addressBookSlot ? (
          <section
            className="kibo-module-card"
            aria-label="Address book"
            hidden={!showModule("address_book")}
          >
            <div className="kibo-embedded-slot">{addressBookSlot}</div>
          </section>
        ) : null}

        {blocklistSlot ? (
          <section
            className="kibo-module-card"
            aria-label="Blocklist"
            hidden={!showModule("blocklist")}
          >
            <div className="kibo-embedded-slot">{blocklistSlot}</div>
          </section>
        ) : null}
      </div>

      {showLogsModal ? (
        <div
          className="kibo-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="kibo-logs-modal-title"
          onMouseDown={() => onShowLogsModalChange(false)}
        >
          <div
            className="kibo-json-modal kibo-logs-modal"
            onMouseDown={(event) => event.stopPropagation()}
          >
            <div className="kibo-json-modal-head">
              <h2 id="kibo-logs-modal-title">Activity Logs ({logs.length})</h2>
              <div className="kibo-json-modal-actions">
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  aria-label="Close activity logs modal"
                  onClick={() => onShowLogsModalChange(false)}
                >
                  X
                </button>
              </div>
            </div>
            <ActivityLog logs={logs} displayNames={displayNames} />
          </div>
        </div>
      ) : null}
    </div>
  );
}
