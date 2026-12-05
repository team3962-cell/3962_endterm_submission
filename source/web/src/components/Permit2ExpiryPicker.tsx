import { useMemo, useState } from "react";
import { WarnCard } from "./WarnCard";

/** Same word check as the app (tools/base.py mentions_permit2): "permit2", "Permit 2", "permit-2". */
const PERMIT2_WORD = /permit\s*-?\s*2/i;

export function mentionsPermit2(text: string): boolean {
  return PERMIT2_WORD.test(text || "");
}

const pad = (n: number) => String(n).padStart(2, "0");
export const LONG_EXPIRY_SECONDS = 86400;
/** Only technical bound: the end time must fit Permit2's 48-bit expiration (same as the app). */
export const PERMIT2_EXPIRY_TECH_LIMIT = 2 ** 47;

/** The warning shown (popup and Settings) when a permission would last more than 24 hours. */
export function LongExpiryWarning() {
  return (
    <WarnCard role="status" title="Longer than 24 hours">
      <p>
        The spender can use this permission for that whole time. If you approved the wrong spender, a long
        expiry gives it longer to take your tokens. Shorter is safer.
      </p>
    </WarnCard>
  );
}

export const toDateInput = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
export const toTimeInput = (d: Date) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;

export function describeDuration(seconds: number): string {
  const mins = Math.round(seconds / 60);
  if (mins < 60) return `${mins} min`;
  const days = Math.floor(mins / 1440);
  if (days >= 365) {
    const years = Math.round((days / 365) * 10) / 10;
    return years === 1 ? "1 year" : `${years} years`;
  }
  if (days >= 2) return `${days} days`;
  if (days >= 1 && mins % 1440 === 0) return "1 day";
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return m ? `${h} h ${m} min` : `${h} h`;
}

/** Duration choices shown as buttons, here and in Settings -> Signing (a warning shows above 24 hours). */
export const DURATIONS: Array<[string, number]> = [
  ["30 min", 1800],
  ["1 hour", 3600],
  ["6 hours", 21600],
  ["24 hours", 86400],
  ["1 week", 604800],
  ["1 month", 2592000],
  ["1 year", 31536000],
];

type DurationButtonsProps = {
  selected: number | null;
  onPick: (seconds: number) => void;
  disabled?: boolean;
  labelId: string;
};

export function DurationButtons({ selected, onPick, disabled, labelId }: DurationButtonsProps) {
  return (
    <div className="kibo-duration-row" role="radiogroup" aria-labelledby={labelId}>
      {DURATIONS.map(([label, s]) => {
        return (
          <button
            key={label}
            type="button"
            role="radio"
            aria-checked={selected === s}
            className={selected === s ? "kibo-duration-btn is-active" : "kibo-duration-btn"}
            disabled={disabled}
            onClick={() => onPick(s)}
          >
            {label}
          </button>
        );
      })}
    </div>
  );
}

type Props = {
  /** Default expiry from Settings, used to fill the picker. */
  defaultSeconds: number;
  /** Longest expiry the policy allows (max_permit_deadline_seconds). */
  maxSeconds: number;
  onConfirm: (expiryUnix: number) => void;
  onCancel: () => void;
  onOpenSettings: () => void;
};

/** Settings -> Signing -> Permit2 expiry "Set every time": shown before a request that names Permit2 is sent. */
export function Permit2ExpiryPicker({ defaultSeconds, maxSeconds, onConfirm, onCancel, onOpenSettings }: Props) {
  const firstSeconds = Math.min(defaultSeconds, maxSeconds);
  const start = useMemo(() => new Date(Date.now() + firstSeconds * 1000), [firstSeconds]);
  const [date, setDate] = useState(toDateInput(start));
  const [time, setTime] = useState(toTimeInput(start));
  const [duration, setDuration] = useState<number | null>(
    DURATIONS.some(([, s]) => s === firstSeconds) ? firstSeconds : null
  );

  const now = Date.now();
  const picked = date && time ? new Date(`${date}T${time}`) : null;
  const pickedMs = picked && !Number.isNaN(picked.getTime()) ? picked.getTime() : null;
  const left = pickedMs !== null ? Math.floor((pickedMs - now) / 1000) : null;
  const error =
    left === null
      ? "Pick a date and a time."
      : left < 60
        ? "That time is too soon or has passed: pick at least 1 minute from now."
        : left > maxSeconds
          ? "That date is too far away to be stored by Permit2. Pick an earlier date."
          : null;

  const pickDuration = (seconds: number) => {
    const d = new Date(Date.now() + seconds * 1000);
    setDate(toDateInput(d));
    setTime(toTimeInput(d));
    setDuration(seconds);
  };

  return (
    <section className="kibo-permit2-picker" role="dialog" aria-labelledby="permit2-picker-title">
      <header className="kibo-permit2-section kibo-permit2-head">
        <h4 id="permit2-picker-title" className="kibo-permit2-title">
          When should this Permit2 permission end?
        </h4>
        <p className="kibo-permit2-sub">
          Your request uses Permit2. The spender can use the permission only until this date and time.
        </p>
      </header>

      <div className="kibo-permit2-section">
        <span id="permit2-duration-label" className="kibo-permit2-label">
          Duration
        </span>
        <DurationButtons
          selected={duration}
          onPick={pickDuration}
          labelId="permit2-duration-label"
        />
        <div className="kibo-permit2-fields">
          <label className="kibo-permit2-field" htmlFor="permit2-expiry-date">
            <span className="kibo-permit2-label">Date</span>
            <input
              id="permit2-expiry-date"
              type="date"
              value={date}
              min={toDateInput(new Date(now))}
              onChange={(e) => {
                setDate(e.target.value);
                setDuration(null);
              }}
            />
          </label>
          <label className="kibo-permit2-field" htmlFor="permit2-expiry-time">
            <span className="kibo-permit2-label">Time</span>
            <input
              id="permit2-expiry-time"
              type="time"
              value={time}
              onChange={(e) => {
                setTime(e.target.value);
                setDuration(null);
              }}
            />
          </label>
        </div>
      </div>

      {error === null && left !== null && left > LONG_EXPIRY_SECONDS ? (
        <div className="kibo-permit2-section kibo-permit2-warn">
          <LongExpiryWarning />
        </div>
      ) : null}

      <div className="kibo-permit2-section kibo-permit2-footer">
        <p className={error ? "kibo-permit2-ends is-error" : "kibo-permit2-ends"} role="status">
          {error ??
            `Ends ${picked!.toLocaleString(undefined, {
              weekday: "short",
              day: "numeric",
              month: "short",
              hour: "2-digit",
              minute: "2-digit",
              hour12: false,
            })} (in ${describeDuration(left!)}).`}
        </p>
        <div className="kibo-permit2-actions">
          <button type="button" className="btn btn-ghost" onClick={onCancel}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={error !== null}
            onClick={() => {
              if (pickedMs !== null && error === null) onConfirm(Math.floor(pickedMs / 1000));
            }}
          >
            Run with this expiry
          </button>
        </div>
      </div>

      <p className="kibo-permit2-section kibo-permit2-hint">
        You can also set a default expiry in{" "}
        <button type="button" className="kibo-permit2-link" onClick={onOpenSettings}>
          Settings → Signing
        </button>{" "}
        (Permit2 expiry: Default) so you are not asked every time.
      </p>
    </section>
  );
}
