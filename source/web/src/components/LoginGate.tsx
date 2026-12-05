import {
  useEffect,
  useRef,
  useState,
  type ClipboardEvent,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import type { BridgeConnectionState, DiscoveredWallet } from "../types";
import { EthDiamond, KiboLogo } from "./EthDiamond";
import "./LoginGate.css";
import { pickWallet } from "../walletChoice";

export interface LoginGateProps {
  unlocked: boolean;
  onUnlock: () => void;
  connectors: DiscoveredWallet[];
  walletName: string;
  address: string | null;
  chainId: number | null;
  connectError: string | null;
  onConnectWallet: (connectorId: string) => void;
  /** The wallet chosen in Settings (saved in the settings file), if any. */
  preferredWalletId?: string | null;
  /** The app's settings (with the saved wallet choice) have arrived after the PIN. */
  settingsReady?: boolean;
  onDisconnectWallet?: () => void;
  bridgeStatus: BridgeConnectionState;
  onReconnectBridge: () => void;
  onCancelSession?: () => void;
  pinConfigured: boolean | null;
  pinVerified: boolean;
  pinPending: boolean;
  pinResult: { seq: number; ok: boolean; message: string } | null;
  onSubmitPin: (mode: "existing" | "setup", pin: string) => boolean;
  /** First-run setup shown once, right after a new pincode is set; call `done` to go on to the wallet. */
  renderWelcome?: (done: () => void) => ReactNode;
}

type GateStep = "landing" | "pincode" | "welcome" | "connecting";
type PinMode = "existing" | "setup";
type ConnectPhase = "auto" | "fallback";

const EMPTY_PIN = ["", "", "", "", "", ""];
const AUTO_CONNECT_TIMEOUT_MS = 8_000;
const FALLBACK_COUNTDOWN_SECONDS = 6;

const TYPEWRITER_PHRASES = [
  "Need to send ETH?",
  "Need to swap tokens?",
  "Need to check a wallet?",
  "Need a quick balance check?",
  "Whatever you want...",
] as const;

function HeroTypographyLockup() {
  const [typedText, setTypedText] = useState("");
  const [showKiboIt, setShowKiboIt] = useState(false);

  useEffect(() => {
    if (
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
    ) {
      setTypedText("Whatever you want...");
      setShowKiboIt(true);
      return;
    }

    let phraseIdx = 0;
    let charIdx = 0;
    let deleting = false;
    let timer = 0;
    let cancelled = false;

    const tick = () => {
      if (cancelled) return;
      const phrase = TYPEWRITER_PHRASES[phraseIdx];

      if (!deleting) {
        charIdx += 1;
        setTypedText(phrase.slice(0, charIdx));
        if (charIdx < phrase.length) {
          timer = window.setTimeout(tick, 45);
        } else {
          setShowKiboIt(true);
          deleting = true;
          timer = window.setTimeout(
            tick,
            phraseIdx === TYPEWRITER_PHRASES.length - 1 ? 1100 : 500
          );
        }
      } else {
        charIdx -= 1;
        setTypedText(phrase.slice(0, charIdx));
        if (charIdx > 0) {
          timer = window.setTimeout(tick, 24);
        } else {
          deleting = false;
          phraseIdx = (phraseIdx + 1) % TYPEWRITER_PHRASES.length;
          timer = window.setTimeout(tick, 180);
        }
      }
    };

    timer = window.setTimeout(tick, 180);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, []);

  return (
    <div className="kibo-lockup-stage">
      <div className="kibo-typewriter-line" aria-live="polite">
        <span className="kibo-typewriter-text">{typedText}</span>
        <span className="kibo-typewriter-cursor" aria-hidden="true">
          |
        </span>
      </div>

      <div
        className={`kibo-it-stage${showKiboIt ? " is-visible" : ""}`}
        aria-hidden={!showKiboIt}
      >
        <div className="kibo-it-row">
          <span className="kibo-hero-wordmark" aria-label="Kibo">
            <span>K</span>
            <span className="kibo-i">
              <span className="kibo-i-dot" aria-hidden="true" />
              <span className="kibo-i-trunk">{"\u0131"}</span>
            </span>
            <span>b</span>
            <span className="kibo-o-wrap">
              <span className="kibo-o-peek" aria-hidden="true">
                <KiboLogo className="kibo-o-peek-svg" />
              </span>
              <span className="kibo-o-glyph">o</span>
            </span>
          </span>

          <div className="kibo-it-lockup" aria-hidden="true">
            <div className="kibo-it-i">
              <div className="kibo-it-tittle">
                <EthDiamond className="kibo-it-diamond" color="#090A0F" />
              </div>
              <div className="kibo-it-i-stem" />
            </div>
            <div className="kibo-it-t">
              <div className="kibo-it-t-cross" />
              <div className="kibo-it-t-stem" />
            </div>
            <div className="kibo-it-dot">
              <EthDiamond className="kibo-it-diamond" color="#090A0F" />
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

export function LoginGate({
  unlocked,
  onUnlock,
  connectors,
  address,
  connectError,
  onConnectWallet,
  preferredWalletId = null,
  settingsReady = true,
  bridgeStatus,
  onReconnectBridge,
  pinConfigured,
  pinVerified,
  pinPending,
  pinResult,
  onSubmitPin,
  renderWelcome,
}: LoginGateProps) {
  const [step, setStep] = useState<GateStep>("landing");
  const [connectPhase, setConnectPhase] = useState<ConnectPhase>("auto");
  const [fallbackSeconds, setFallbackSeconds] = useState<number>(
    FALLBACK_COUNTDOWN_SECONDS
  );
  // No tabs: the bridge says whether a pincode is set. Setting one up is offered only the first time;
  // after that the screen only asks for the existing pincode.
  const pinMode: PinMode = pinConfigured === false ? "setup" : "existing";
  const [pinDigits, setPinDigits] = useState<string[]>(EMPTY_PIN);
  const [pinError, setPinError] = useState<string | null>(null);
  const pinInputRefs = useRef<Array<HTMLInputElement | null>>([]);
  const handledPinSeqRef = useRef(0);
  // The mode of the PIN just sent: a successful "setup" (the first pincode) opens the welcome steps.
  const submittedModeRef = useRef<PinMode>("existing");
  const autoAttemptedRef = useRef(false);
  const waitingForErrorClearRef = useRef(false);
  const onUnlockRef = useRef(onUnlock);
  onUnlockRef.current = onUnlock;
  const onConnectWalletRef = useRef(onConnectWallet);
  onConnectWalletRef.current = onConnectWallet;

  // The wallet chosen in Settings -> Wallet & Bridge (if installed), else the first one found.
  const primaryConnector: DiscoveredWallet | null = pickWallet(connectors, preferredWalletId);

  useEffect(() => {
    if (!unlocked) {
      setStep("landing");
      setConnectPhase("auto");
      setFallbackSeconds(FALLBACK_COUNTDOWN_SECONDS);
      autoAttemptedRef.current = false;
      waitingForErrorClearRef.current = false;
      setPinDigits(EMPTY_PIN);
      setPinError(null);
    }
  }, [unlocked]);

  // Guard connecting state and enter the app at once as soon as a wallet is connected.
  useEffect(() => {
    if (unlocked || step !== "connecting") return;
    if (!pinVerified || bridgeStatus === "disconnected") {
      setStep("pincode");
      return;
    }
    if (address !== null) {
      onUnlockRef.current();
    }
  }, [unlocked, step, pinVerified, bridgeStatus, address]);

  // One automatic wallet connection attempt per PIN entry.
  useEffect(() => {
    if (unlocked || step !== "connecting" || connectPhase !== "auto") return;
    if (!pinVerified || bridgeStatus === "disconnected" || address !== null) return;
    // Wait for the settings (they carry the saved wallet choice) so the right wallet is used.
    if (!settingsReady) return;
    if (autoAttemptedRef.current) return;

    autoAttemptedRef.current = true;
    if (!primaryConnector) {
      setConnectPhase("fallback");
      setFallbackSeconds(FALLBACK_COUNTDOWN_SECONDS);
      return;
    }
    waitingForErrorClearRef.current = connectError !== null;
    onConnectWalletRef.current(primaryConnector.id);
  }, [
    unlocked,
    step,
    connectPhase,
    pinVerified,
    bridgeStatus,
    address,
    primaryConnector,
    connectError,
    settingsReady,
  ]);

  // Switch to the manual fallback immediately if the automatic attempt errors or is rejected.
  useEffect(() => {
    if (unlocked || step !== "connecting" || connectPhase !== "auto") return;
    if (!autoAttemptedRef.current) return;
    if (connectError === null) {
      waitingForErrorClearRef.current = false;
      return;
    }
    if (!waitingForErrorClearRef.current) {
      setConnectPhase("fallback");
      setFallbackSeconds(FALLBACK_COUNTDOWN_SECONDS);
    }
  }, [unlocked, step, connectPhase, connectError]);

  // Fall back to the manual connect path if the automatic attempt gets no answer within 8 s.
  useEffect(() => {
    if (unlocked || step !== "connecting" || connectPhase !== "auto") return;
    if (!pinVerified || bridgeStatus === "disconnected" || address !== null) return;
    const timer = window.setTimeout(() => {
      setConnectPhase("fallback");
      setFallbackSeconds(FALLBACK_COUNTDOWN_SECONDS);
    }, AUTO_CONNECT_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, [unlocked, step, connectPhase, pinVerified, bridgeStatus, address]);

  // In fallback mode, count down 6 s and enter the app anyway with the wallet disconnected.
  useEffect(() => {
    if (unlocked || step !== "connecting" || connectPhase !== "fallback") return;
    if (!pinVerified || bridgeStatus === "disconnected" || address !== null) return;

    const deadline = Date.now() + FALLBACK_COUNTDOWN_SECONDS * 1000;
    setFallbackSeconds(FALLBACK_COUNTDOWN_SECONDS);

    const interval = window.setInterval(() => {
      const remaining = Math.ceil((deadline - Date.now()) / 1000);
      if (remaining <= 0) {
        window.clearInterval(interval);
        setFallbackSeconds(0);
        onUnlockRef.current();
      } else {
        setFallbackSeconds(remaining);
      }
    }, 250);

    return () => window.clearInterval(interval);
  }, [unlocked, step, connectPhase, pinVerified, bridgeStatus, address]);

  useEffect(() => {
    if (step === "pincode") {
      const timer = window.setTimeout(() => {
        pinInputRefs.current[0]?.focus();
      }, 0);
      return () => window.clearTimeout(timer);
    }
  }, [step]);

  useEffect(() => {
    if (!pinResult || pinResult.seq === handledPinSeqRef.current) return;
    handledPinSeqRef.current = pinResult.seq;
    if (pinResult.ok) {
      if (step === "pincode") {
        setPinDigits(EMPTY_PIN);
        setPinError(null);
        autoAttemptedRef.current = false;
        waitingForErrorClearRef.current = false;
        setConnectPhase("auto");
        setFallbackSeconds(FALLBACK_COUNTDOWN_SECONDS);
        setStep(submittedModeRef.current === "setup" && renderWelcome ? "welcome" : "connecting");
      }
    } else {
      setPinError(pinResult.message);
    }
  }, [pinResult, step, renderWelcome]);

  // The welcome steps need the verified bridge; if it drops, go back to the pincode.
  useEffect(() => {
    if (unlocked || step !== "welcome") return;
    if (!pinVerified || bridgeStatus === "disconnected") setStep("pincode");
  }, [unlocked, step, pinVerified, bridgeStatus]);

  const finishWelcome = () => {
    autoAttemptedRef.current = false;
    waitingForErrorClearRef.current = false;
    setConnectPhase("auto");
    setFallbackSeconds(FALLBACK_COUNTDOWN_SECONDS);
    setStep("connecting");
  };

  useEffect(() => {
    if (step !== "pincode" || !pinError || pinPending) return;
    const timer = window.setTimeout(() => {
      const lastInput = pinInputRefs.current[5];
      if (!lastInput || lastInput.disabled) return;
      lastInput.focus();
      const len = lastInput.value.length;
      lastInput.setSelectionRange(len, len);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [step, pinError, pinPending]);

  if (unlocked) {
    return null;
  }

  const handleNext = () => {
    if (pinPending) return;
    const joined = pinDigits.join("");
    if (!/^[0-9]{6}$/.test(joined)) {
      setPinError("Enter all 6 digits of your pincode to continue.");
      return;
    }
    setPinError(null);
    submittedModeRef.current = pinMode;
    const sent = onSubmitPin(pinMode, joined);
    if (!sent) {
      setPinError(
        "Cannot reach the local bridge. Make sure the backend is running and try again."
      );
    }
  };

  const handleDigitChange = (index: number, rawValue: string) => {
    const cleaned = rawValue.replace(/\D/g, "");
    const nextDigit = cleaned.slice(-1);
    setPinDigits((prev) => {
      const next = [...prev];
      next[index] = nextDigit;
      return next;
    });
    setPinError(null);
    if (nextDigit && index < 5) {
      pinInputRefs.current[index + 1]?.focus();
    }
  };

  const handleDigitKeyDown = (
    index: number,
    event: KeyboardEvent<HTMLInputElement>
  ) => {
    if (event.key === "Enter") {
      event.preventDefault();
      handleNext();
      return;
    }
    if (event.key === "Backspace") {
      if (pinDigits[index]) {
        setPinDigits((prev) => {
          const next = [...prev];
          next[index] = "";
          return next;
        });
        setPinError(null);
      } else if (index > 0) {
        setPinDigits((prev) => {
          const next = [...prev];
          next[index - 1] = "";
          return next;
        });
        pinInputRefs.current[index - 1]?.focus();
      }
      event.preventDefault();
      return;
    }
    if (event.key === "ArrowLeft" && index > 0) {
      pinInputRefs.current[index - 1]?.focus();
      event.preventDefault();
    }
    if (event.key === "ArrowRight" && index < 5) {
      pinInputRefs.current[index + 1]?.focus();
      event.preventDefault();
    }
  };

  const handleDigitPaste = (event: ClipboardEvent<HTMLInputElement>) => {
    event.preventDefault();
    const digits = (event.clipboardData?.getData("text") ?? "")
      .replace(/\D/g, "")
      .slice(0, 6)
      .split("");
    if (digits.length === 0) return;
    setPinDigits((prev) => prev.map((_, idx) => digits[idx] ?? ""));
    setPinError(null);
    const focusIndex = Math.min(5, Math.max(0, digits.length - 1));
    pinInputRefs.current[focusIndex]?.focus();
  };

  return (
    <div className="kibo-landing">
      <header className="kibo-landing-header">
        <div className="kibo-brand-left">
          <div className="kibo-brand-badge">
            <KiboLogo className="kibo-eth-icon" />
          </div>
          <div className="kibo-brand-copy">
            <span className="kibo-brand-wordmark">
              <span>K</span>
              <span className="kibo-i">
                <span className="kibo-i-dot" aria-hidden="true" />
                {"\u0131"}
              </span>
              <span>bo</span>
            </span>
          </div>
        </div>
      </header>

      <main className="kibo-hero-center">
        <HeroTypographyLockup />
        <button
          type="button"
          className="kibo-login-btn"
          onClick={() => {
            if (bridgeStatus === "disconnected") {
              onReconnectBridge();
            }
            setStep("pincode");
          }}
        >
          LOGIN
        </button>
      </main>

      {step !== "landing" ? (
        <div
          className="kibo-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby={
            step === "pincode"
              ? "kibo-pincode-title"
              : step === "welcome"
                ? "kibo-welcome-title"
                : "kibo-connect-title"
          }
        >
          {step === "welcome" && renderWelcome ? (
            renderWelcome(finishWelcome)
          ) : (
          <div className="kibo-auth-modal">
            {step === "pincode" ? (
              <>
                <div className="kibo-modal-top-row">
                  <div id="kibo-pincode-title" className="kibo-modal-title-left">
                    {pinMode === "setup" ? "SET YOUR PINCODE" : "ENTER YOUR PINCODE"}
                  </div>
                  <button
                    type="button"
                    className="kibo-modal-close-cross"
                    aria-label="Close"
                    onClick={() => {
                      setPinError(null);
                      setStep("landing");
                    }}
                  >
                    ✕
                  </button>
                </div>

                {pinMode === "setup" ? (
                  <p className="kibo-pin-hint">First time here: choose a 6-digit pincode. You will enter it each time you open Kibo.</p>
                ) : null}

                <div className="kibo-pin-grid">
                  {pinDigits.map((digit, idx) => (
                    <input
                      key={idx}
                      ref={(el) => {
                        pinInputRefs.current[idx] = el;
                      }}
                      id={`pincode-digit-${idx + 1}`}
                      name={`pincodeDigit${idx + 1}`}
                      type="password"
                      inputMode="numeric"
                      maxLength={1}
                      autoComplete="off"
                      disabled={pinPending}
                      className="kibo-pin-box"
                      aria-label={`Pincode digit ${idx + 1}`}
                      value={digit}
                      onChange={(e) => handleDigitChange(idx, e.target.value)}
                      onKeyDown={(e) => handleDigitKeyDown(idx, e)}
                      onPaste={handleDigitPaste}
                    />
                  ))}
                </div>

                {pinError ? (
                  <p className="kibo-modal-error" role="alert">
                    {pinError}
                  </p>
                ) : null}

                {bridgeStatus === "disconnected" ? (
                  <div className="kibo-modal-actions">
                    <button
                      type="button"
                      className="kibo-modal-link-btn"
                      onClick={onReconnectBridge}
                    >
                      Reconnect to local bridge
                    </button>
                  </div>
                ) : null}

                <div className="kibo-modal-actions">
                  <button
                    type="button"
                    disabled={pinPending}
                    className="kibo-next-btn"
                    onClick={handleNext}
                  >
                    {pinPending ? "CHECKING..." : "NEXT"}
                  </button>
                </div>
              </>
            ) : (
              <>
                <div id="kibo-connect-title" className="kibo-modal-pill-header">
                  CONNECTING TO YOUR WALLET
                </div>

                <div className="kibo-wave-dots" aria-hidden="true">
                  <span className="kibo-wave-dot" />
                  <span className="kibo-wave-dot" />
                  <span className="kibo-wave-dot" />
                  <span className="kibo-wave-dot" />
                </div>

                {connectPhase === "fallback" ? (
                  <>
                    <p
                      className="kibo-connect-countdown"
                      role="status"
                      aria-live="polite"
                    >
                      Entering the app in {fallbackSeconds} s…
                    </p>

                    {connectError ? (
                      <p className="kibo-modal-error" role="alert">
                        {connectError}
                      </p>
                    ) : null}
                  </>
                ) : null}
              </>
            )}
          </div>
          )}
        </div>
      ) : null}
    </div>
  );
}
