import { useEffect, useState } from "react";
import { annotateAddressesWithNames, formatRelativeTime } from "../state";

export interface ActivityLogProps {
  logs: string[];
  displayNames?: Record<string, string>;
}

function parseLogEntry(entry: string): { timeMs: number | null; exactTime: string; task: string } {
  const match = entry.match(
    /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?)\s+(.*)$/
  );
  if (!match) {
    return { timeMs: null, exactTime: "—", task: entry };
  }
  const [, iso, task] = match;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return { timeMs: null, exactTime: iso, task };
  }
  const exactTime = parsed.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
  return { timeMs: parsed.getTime(), exactTime, task };
}

export function ActivityLog({ logs, displayNames }: ActivityLogProps) {
  const [nowMs, setNowMs] = useState(() => Date.now());

  useEffect(() => {
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 30_000);
    return () => window.clearInterval(id);
  }, []);

  if (logs.length === 0) {
    return <p className="kibo-logs-empty">No activity recorded yet.</p>;
  }

  return (
    <div className="kibo-logs-table-wrap">
      <table className="kibo-logs-table">
        <thead>
          <tr>
            <th scope="col">Date &amp; Time</th>
            <th scope="col">Task</th>
          </tr>
        </thead>
        <tbody>
          {logs.map((entry, idx) => {
            const { timeMs, exactTime, task } = parseLogEntry(entry);
            const displayTime =
              timeMs !== null ? formatRelativeTime(Math.floor((nowMs - timeMs) / 1000)) : exactTime;
            return (
              <tr key={`${idx}-${entry}`}>
                <td className="kibo-logs-time" title={exactTime}>{displayTime}</td>
                <td className="kibo-logs-task">{annotateAddressesWithNames(task, displayNames)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
