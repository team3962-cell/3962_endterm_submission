import { useEffect, useRef, useState } from "react";

/**
 * Full-screen notice while this computer has no network.
 *
 * Privacy and reliability (FIX62): it relies only on the browser's own offline/online events,
 * and never asks an outside server. The old check sent a request to Google's connectivity check
 * (then 1.1.1.1) every 8 seconds, which told Google every few seconds that the app was open, and
 * showed "no internet" whenever both of those servers were down or blocked while the network
 * was fine. A network that is connected but has no internet is not caught here: the request
 * that needed the internet fails with its own error instead.
 */
export interface NoInternetOverlayProps {
  /** Controlled dismissal state (reset to false automatically when the connection returns). */
  dismissed?: boolean;
  /** Called when the browser's online/offline status changes. */
  onOfflineChange?: (offline: boolean) => void;
  /** Called when the user clicks "Continue offline". */
  onContinueOffline?: () => void;
  /** Called when the user clicks the persistent Offline indicator to reopen the notice. */
  onReopen?: () => void;
}

function OfflineIcon({ size = 14 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M2 2l20 20" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
      <path
        d="M8.53 16.11a6 6 0 0 1 6.95 0"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M5 12.55a10.94 10.94 0 0 1 5.17-2.39"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M14.2 10.22a10.94 10.94 0 0 1 4.8 2.33"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M1.42 9a15.91 15.91 0 0 1 4.7-2.88"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M10.71 5.05A16 16 0 0 1 22.58 9"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="12" cy="20" r="1.2" fill="currentColor" />
    </svg>
  );
}

export function NoInternetOverlay({
  dismissed,
  onOfflineChange,
  onContinueOffline,
  onReopen,
}: NoInternetOverlayProps = {}) {
  const [offline, setOffline] = useState<boolean>(() =>
    typeof navigator !== "undefined" ? !navigator.onLine : false
  );
  const [localDismissed, setLocalDismissed] = useState(false);
  const onOfflineChangeRef = useRef(onOfflineChange);
  onOfflineChangeRef.current = onOfflineChange;

  useEffect(() => {
    const handleOffline = () => {
      setOffline(true);
      setLocalDismissed(false);
      onOfflineChangeRef.current?.(true);
    };
    const handleOnline = () => {
      setOffline(false);
      setLocalDismissed(false);
      onOfflineChangeRef.current?.(false);
    };
    window.addEventListener("offline", handleOffline);
    window.addEventListener("online", handleOnline);
    return () => {
      window.removeEventListener("offline", handleOffline);
      window.removeEventListener("online", handleOnline);
    };
  }, []);

  if (!offline) return null;

  const isDismissed = dismissed ?? localDismissed;

  const handleContinueOffline = () => {
    setLocalDismissed(true);
    onContinueOffline?.();
  };

  const handleReopen = () => {
    setLocalDismissed(false);
    onReopen?.();
  };

  if (isDismissed) {
    return (
      <button
        type="button"
        className="wb-offline-pill"
        onClick={handleReopen}
        title="You are offline. Local models, Anvil, and your wallet still work. Click for details."
        aria-label="Offline — click for offline details"
      >
        <OfflineIcon size={14} />
        <span>Offline</span>
      </button>
    );
  }

  return (
    <div
      className="kibo-no-internet-backdrop"
      role="alertdialog"
      aria-modal="true"
      aria-live="assertive"
      aria-labelledby="kibo-no-internet-title"
      aria-describedby="kibo-no-internet-desc"
    >
      <div className="kibo-no-internet-modal">
        <div className="kibo-no-internet-icon" aria-hidden="true">
          <OfflineIcon size={42} />
        </div>

        <h2 id="kibo-no-internet-title" className="kibo-no-internet-title">
          No Internet Connection
        </h2>

        <p id="kibo-no-internet-desc" className="kibo-no-internet-message">
          No internet, please connect to a different network
        </p>

        <p className="kibo-no-internet-local-note">
          Local models, Anvil, and your wallet still work offline.
        </p>

        <div className="kibo-no-internet-status">
          <span>Waiting for the network to come back...</span>
        </div>

        <button
          type="button"
          className="btn btn-secondary wb-continue-offline-btn"
          onClick={handleContinueOffline}
        >
          Continue offline
        </button>
      </div>
    </div>
  );
}
