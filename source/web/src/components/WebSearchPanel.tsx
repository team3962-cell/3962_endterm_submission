import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import type { SettingsSectionHandle } from "../bridge";
import type { SearchOption } from "../types";

export interface WebSearchPanelProps {
  bridgeReady: boolean;
  runActive: boolean;
  searchOptions: SearchOption[];
  setupNotice: { ok: boolean; message: string; code?: string } | null;
  onSearchKeyAction: (
    action: "save" | "delete",
    searchId: string,
    label: string,
    apiKey?: string
  ) => boolean;
}

function formatSearchKeyStatus(opt: SearchOption): string {
  if (opt.keySource === "saved") {
    return "Key saved";
  }
  if (opt.keySource === "keystore") {
    return "Key saved in your system keystore";
  }
  if (opt.hasKey) {
    return "Using TAVILY_API_KEY from the environment";
  }
  return "No key";
}

/** Tavily API keys. Save and Delete apply immediately. */
export const WebSearchPanel = forwardRef<SettingsSectionHandle, WebSearchPanelProps>(function WebSearchPanel(
  { bridgeReady, runActive, searchOptions, setupNotice, onSearchKeyAction },
  ref
) {
  const tavilyOptions = searchOptions.filter((opt) => opt.kind === "tavily");
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [busyKey, setBusyKey] = useState<{ action: "save" | "delete"; id: string } | null>(null);
  const [keyError, setKeyError] = useState<string | null>(null);
  const pendingKeyRef = useRef<{ action: "save" | "delete"; id: string } | null>(null);

  useEffect(() => {
    if (!setupNotice || !pendingKeyRef.current) return;
    const pending = pendingKeyRef.current;
    pendingKeyRef.current = null;
    setBusyKey(null);
    if (setupNotice.ok) {
      setKeyError(null);
      if (pending.action === "save") {
        setDrafts((prev) => {
          if (!(pending.id in prev)) return prev;
          const next = { ...prev };
          delete next[pending.id];
          return next;
        });
      }
    } else {
      setKeyError(
        setupNotice.message ||
          `Could not ${pending.action === "save" ? "save" : "delete"} the Tavily API key.`
      );
    }
  }, [setupNotice]);

  useImperativeHandle(
    ref,
    () => ({
      collect: () => {
        const edits: Array<{ id: string; label: string; key: string }> = [];
        for (const opt of tavilyOptions) {
          const key = (drafts[opt.id] ?? "").trim();
          if (key && !opt.hasKey) edits.push({ id: opt.id, label: opt.label, key });
        }
        if (edits.length === 0) return { changes: [] };
        if (edits.length > 1) {
          return {
            changes: edits.map((e) => `${e.label} key`),
            error: "Change one web search key at a time: save, then change the next one.",
          };
        }
        const e = edits[0];
        return {
          setup: { search: e.id, searchApiKey: e.key },
          changes: [`${e.label}: new API key`],
        };
      },
      reset: () => {
        setDrafts({});
        pendingKeyRef.current = null;
        setBusyKey(null);
        setKeyError(null);
      },
    }),
    [tavilyOptions, drafts]
  );

  const handleDelete = (opt: SearchOption) => {
    if (!bridgeReady || runActive || busyKey !== null) return;
    setKeyError(null);
    setDrafts((prev) => {
      if (!(opt.id in prev)) return prev;
      const next = { ...prev };
      delete next[opt.id];
      return next;
    });
    const sent = onSearchKeyAction("delete", opt.id, opt.label);
    if (sent) {
      pendingKeyRef.current = { action: "delete", id: opt.id };
      setBusyKey({ action: "delete", id: opt.id });
    } else {
      setKeyError("The access layer is not connected. Start it (or reconnect), then try again.");
    }
  };

  const handleSave = (opt: SearchOption) => {
    if (!bridgeReady || runActive || busyKey !== null) return;
    const key = (drafts[opt.id] ?? "").trim();
    if (!key) return;
    setKeyError(null);
    const sent = onSearchKeyAction("save", opt.id, opt.label, key);
    if (sent) {
      pendingKeyRef.current = { action: "save", id: opt.id };
      setBusyKey({ action: "save", id: opt.id });
    } else {
      setKeyError("The access layer is not connected. Start it (or reconnect), then try again.");
    }
  };

  return (
    <section className="card setup-card" aria-label="Tavily API key">
      <p className="setup-note">
        Paste a Tavily API key to use Tavily web search. The key is kept on this computer only and is never
        shown again. Save and Delete apply immediately.
      </p>

      {tavilyOptions.length === 0 ? (
        <p className="setup-note">
          No Tavily search provider is configured in settings.
        </p>
      ) : (
        tavilyOptions.map((opt) => {
          const draft = drafts[opt.id] ?? "";
          const isDeleting = busyKey?.action === "delete" && busyKey.id === opt.id;
          const isSaving = busyKey?.action === "save" && busyKey.id === opt.id;
          return (
            <div key={opt.id} className="kibo-subpanel">
              {/* FL-088: where the key comes from (keystore, saved, environment), in the flat layout of 8fe04f3. */}
              <p className="setup-note" data-testid={`search-key-status-${opt.id}`}>
                {formatSearchKeyStatus(opt)}
              </p>
              {opt.hasKey ? (
                <div className="setup-field">
                  <span>Tavily API key</span>
                  <div className="kibo-masked-key-box" aria-label={`${opt.label} API key is set`}>
                    <span className="kibo-masked-key-dots" aria-hidden="true">
                      ••••••••••••••••••••••••
                    </span>
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      disabled={!bridgeReady || runActive || busyKey !== null}
                      title="Delete the saved Tavily API key"
                      onClick={() => handleDelete(opt)}
                    >
                      {isDeleting ? "Deleting..." : "Delete"}
                    </button>
                  </div>
                </div>
              ) : (
                <label className="setup-field" htmlFor={`search-api-key-${opt.id}`}>
                  <span>Tavily API key</span>
                  <div className="kibo-key-input-row">
                    <input
                      id={`search-api-key-${opt.id}`}
                      name={`searchApiKey_${opt.id}`}
                      type="password"
                      autoComplete="off"
                      value={draft}
                      placeholder="tvly-..."
                      disabled={!bridgeReady || runActive || busyKey !== null}
                      onChange={(e) =>
                        setDrafts((prev) => ({ ...prev, [opt.id]: e.target.value }))
                      }
                    />
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={!bridgeReady || runActive || busyKey !== null || !draft.trim()}
                      title="Save Tavily API key"
                      onClick={() => handleSave(opt)}
                    >
                      {isSaving ? "Saving..." : "Save"}
                    </button>
                  </div>
                </label>
              )}
              {keyError ? (
                <p className="setup-note" role="alert">
                  {keyError}
                </p>
              ) : null}
            </div>
          );
        })
      )}

    </section>
  );
});
