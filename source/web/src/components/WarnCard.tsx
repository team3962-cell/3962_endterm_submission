import type { ReactNode } from "react";

export interface WarnCardProps {
  /** One short line in bold. */
  title: ReactNode;
  /** The explanation (and any actions) under the title. */
  children?: ReactNode;
  /** Show a close button. */
  onDismiss?: () => void;
  /** "alert" for problems the user must act on; "note" (default) for heads-ups. */
  role?: "note" | "alert" | "status";
  className?: string;
}

/** The app's warning card: amber icon, bold title, softer text, optional close button. */
export function WarnCard({ title, children, onDismiss, role = "note", className }: WarnCardProps) {
  return (
    <div className={className ? `warn-card ${className}` : "warn-card"} role={role}>
      <svg className="warn-card-icon" width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
        <path
          d="M10.3 4.2 2.6 17.6A2 2 0 0 0 4.3 20.6h15.4a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0Z"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinejoin="round"
        />
        <path d="M12 9.5v4.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        <circle cx="12" cy="17" r="1.1" fill="currentColor" />
      </svg>
      <div className="warn-card-body">
        <p className="warn-card-title">{title}</p>
        {children ? <div className="warn-card-text">{children}</div> : null}
      </div>
      {onDismiss ? (
        <button type="button" className="warn-card-close" aria-label="Dismiss warning" title="Dismiss" onClick={onDismiss}>
          <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M6 6l12 12M18 6 6 18" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
          </svg>
        </button>
      ) : null}
    </div>
  );
}
