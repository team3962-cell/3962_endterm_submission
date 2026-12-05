import { forwardRef, useEffect, useImperativeHandle, useState, type ReactNode } from "react";
import type { SettingsSectionHandle } from "../bridge";
import type { CloudSetupState } from "../types";

export interface LlamaCppPanelProps {
  bridgeReady: boolean;
  runActive: boolean;
  setup: CloudSetupState | null;
  modelPicker?: ReactNode;
}

type Field = "temperature" | "topP" | "maxTokens" | "repeatPenalty";

const LIMITS: Record<Field, { min: number; max: number; integer: boolean; label: string }> = {
  temperature: { min: 0, max: 2, integer: false, label: "Temperature" },
  topP: { min: 0, max: 1, integer: false, label: "Top-P" },
  maxTokens: { min: 1, max: 131072, integer: true, label: "Max tokens" },
  repeatPenalty: { min: 0, max: 2, integer: false, label: "Repeat penalty" },
};

function asText(value: number | null): string {
  return value === null ? "" : String(value);
}

function isLoopbackUrl(raw: string): boolean {
  try {
    const url = new URL(raw);
    if (url.protocol !== "http:" && url.protocol !== "https:") return false;
    const host = url.hostname.replace(/^\[|\]$/g, "").toLowerCase();
    return host === "localhost" || host.endsWith(".localhost") || host === "::1" || /^127\./.test(host);
  } catch {
    return false;
  }
}

/** llama.cpp endpoint and sampling for the local model. A draft until the Save at the bottom of Settings. */
export const LlamaCppPanel = forwardRef<SettingsSectionHandle, LlamaCppPanelProps>(function LlamaCppPanel(
  { bridgeReady, runActive, setup, modelPicker },
  ref
) {
  const locals = setup?.localModels ?? [];
  const [modelId, setModelId] = useState("");
  const [endpoint, setEndpoint] = useState("");
  const [values, setValues] = useState<Record<Field, string>>({
    temperature: "",
    topP: "",
    maxTokens: "",
    repeatPenalty: "",
  });
  const [seededFor, setSeededFor] = useState<string | null>(null);

  const selected = locals.find((m) => m.id === modelId) ?? locals[0] ?? null;
  const locked = !bridgeReady || runActive;

  useEffect(() => {
    if (!selected || seededFor === selected.id) return;
    setModelId(selected.id);
    setEndpoint(selected.baseUrl);
    setValues({
      temperature: asText(selected.temperature),
      topP: asText(selected.topP),
      maxTokens: asText(selected.maxTokens),
      repeatPenalty: asText(selected.repeatPenalty),
    });
    setSeededFor(selected.id);
  }, [selected, seededFor]);

  useImperativeHandle(
    ref,
    () => ({
      collect: () => {
        if (!selected || seededFor !== selected.id) return { changes: [] };
        const trimmed = endpoint.trim();
        const changed: string[] = [];
        if (trimmed !== selected.baseUrl) changed.push("endpoint");
        for (const f of Object.keys(LIMITS) as Field[]) {
          if (values[f].trim() !== asText(selected[f])) changed.push(LIMITS[f].label.toLowerCase());
        }
        if (changed.length === 0) return { changes: [] };
        const label = `llama.cpp (${selected.label}): ${changed.join(", ")}`;
        if (!isLoopbackUrl(trimmed)) {
          return {
            changes: [label],
            error: "The llama.cpp endpoint must be on this computer: http://127.0.0.1:<port>/v1, localhost or [::1].",
          };
        }
        const parsed: Record<Field, number | null> = { temperature: null, topP: null, maxTokens: null, repeatPenalty: null };
        for (const f of Object.keys(LIMITS) as Field[]) {
          const raw = values[f].trim();
          if (!raw) continue;
          const num = Number(raw);
          const { min, max, integer, label: name } = LIMITS[f];
          if (!Number.isFinite(num) || num < min || num > max || (integer && !Number.isInteger(num))) {
            return {
              changes: [label],
              error: `llama.cpp ${name} must be ${integer ? "a whole number" : "a number"} from ${min} to ${max}, or blank for the default.`,
            };
          }
          parsed[f] = num;
        }
        return { setup: { localModel: { id: selected.id, baseUrl: trimmed, ...parsed } }, changes: [label] };
      },
      reset: () => setSeededFor(null),
    }),
    [selected, seededFor, endpoint, values]
  );

  const field = (name: Field, step: string, placeholder: string) => (
    <label className="kibo-inference-field" htmlFor={`llama-${name}`}>
      <span>{LIMITS[name].label}</span>
      <input
        id={`llama-${name}`}
        name={`llama${name[0].toUpperCase()}${name.slice(1)}`}
        type="number"
        min={LIMITS[name].min}
        max={LIMITS[name].max}
        step={step}
        placeholder={placeholder}
        value={values[name]}
        disabled={locked}
        onChange={(e) => setValues((prev) => ({ ...prev, [name]: e.target.value }))}
      />
    </label>
  );

  return (
    <section className="card setup-card llama-card" aria-labelledby="llama-server-title">
      <h2 id="llama-server-title" className="kibo-static-card-title">
        Local model server (llama.cpp)
      </h2>
      {modelPicker ? <div className="settings-picker-slot">{modelPicker}</div> : null}
      {!selected ? (
        <p className="setup-note">
          {setup ? "No local model is configured in the settings file." : "Waiting for the bridge to report the local model."}
        </p>
      ) : (
        <>
          <p className="setup-note">
            Where the local model runs and how it samples. Leave a number blank for the default (temperature 0;
            the server&apos;s own value for the rest).
          </p>
          {locals.length > 1 ? (
            <label className="kibo-inference-field" htmlFor="llama-model-select">
              <span>Local model</span>
              <select
                id="llama-model-select"
                name="llamaModelSelect"
                value={selected.id}
                onChange={(e) => {
                  setModelId(e.target.value);
                  setSeededFor(null);
                }}
              >
                {locals.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.label}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          <label className="kibo-inference-field" htmlFor="llama-local-endpoint">
            <span>Server endpoint URL</span>
            <input
              id="llama-local-endpoint"
              name="llamaLocalEndpoint"
              type="text"
              value={endpoint}
              disabled={locked}
              onChange={(e) => setEndpoint(e.target.value)}
              placeholder="http://127.0.0.1:8080/v1"
            />
          </label>
          <div className="kibo-inference-grid">
            {field("temperature", "0.05", "0 (default)")}
            {field("topP", "0.05", "server default")}
            {field("maxTokens", "64", "server default")}
            <label className="kibo-inference-field" htmlFor="llama-context-size">
              <span>Context size</span>
              <input
                id="llama-context-size"
                name="llamaContextSize"
                type="text"
                readOnly
                value={selected.nCtx !== null ? String(selected.nCtx) : "unknown"}
                title="Set when llama-server starts (its -c flag); read from the server's /props."
              />
            </label>
            {field("repeatPenalty", "0.05", "server default")}
          </div>
          <p className="setup-note">
            Context size is set when llama-server starts (its <code>-c</code> flag)
            {selected.nCtx === null ? "; it shows unknown while the server is not running" : ""}.
          </p>
        </>
      )}
    </section>
  );
});
