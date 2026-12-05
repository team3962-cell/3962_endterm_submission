import type { CloudSetupState } from "../types";

export interface PlannerModeSwitchProps {
  setup: CloudSetupState | null;
  disabled: boolean;
  onChange: (mode: "local" | "cloud") => boolean;
  preview: boolean;
  previewDisabled?: boolean;
  onPreviewChange: (preview: boolean) => void;
  /** Which switches to show (default both): the Planner lives in AI Model Engine, Execution in Providers. */
  sections?: Array<"planner" | "execution">;
  cloudThreshold?: string;
  onCloudThresholdChange?: (value: string) => void;
  cloudPlannerAsk?: boolean;
  onCloudPlannerAskChange?: (ask: boolean) => void;
}

/** Local | Cloud planner switch + Live | Simulation execution switch in one card. */
export function PlannerModeSwitch({
  setup,
  disabled,
  onChange,
  preview,
  previewDisabled = false,
  onPreviewChange,
  sections = ["planner", "execution"],
  cloudThreshold,
  onCloudThresholdChange,
  cloudPlannerAsk,
  onCloudPlannerAskChange,
}: PlannerModeSwitchProps) {
  const mode = setup?.plannerMode === "cloud" ? "cloud" : "local";
  const hasCloud = (setup?.models ?? []).some((m) => m.kind === "cloud" || m.kind === "oa");
  const plannerOptions: { value: "local" | "cloud"; label: string }[] = [
    { value: "local", label: "Local" },
    { value: "cloud", label: "Cloud" },
  ];
  const execMode: "live" | "simulation" = preview ? "simulation" : "live";
  const execOptions: { value: "live" | "simulation"; label: string }[] = [
    { value: "live", label: "Live" },
    { value: "simulation", label: "Simulation" },
  ];
  return (
    <section
      className="card setup-card planner-mode-card"
      aria-label={sections.length === 1 ? (sections[0] === "planner" ? "Planner" : "Execution mode") : "Planner and execution mode"}
    >
      {sections.includes("planner") ? (
      <>
      <div className="planner-mode-group planner-mode-group-inline">
        <h3 id="planner-mode-title" className="planner-mode-title">
          Planner:
        </h3>
        <div className="planner-mode-switch" role="radiogroup" aria-labelledby="planner-mode-title">
          {plannerOptions.map((o) => (
            <button
              key={o.value}
              type="button"
              role="radio"
              aria-checked={mode === o.value}
              className={mode === o.value ? "planner-mode-btn is-active" : "planner-mode-btn"}
              disabled={disabled || !setup}
              onClick={() => {
                if (o.value !== mode) onChange(o.value);
              }}
            >
              {o.label}
            </button>
          ))}
        </div>
      </div>

      {mode === "local" ? (
        <div className="planner-complexity-section">
          <h4 className="settings-subhead settings-subhead-divided">When to use the cloud model</h4>
          <label className="setup-field" htmlFor="setup-threshold-input">
            <span>Complexity score threshold</span>
            <input
              id="setup-threshold-input"
              name="setupCloudThreshold"
              type="number"
              min={1}
              max={10000}
              step={1}
              placeholder="5"
              disabled={disabled || !setup}
              value={cloudThreshold ?? String(setup?.cloudThreshold ?? 5)}
              onChange={(event) => onCloudThresholdChange?.(event.target.value)}
            />
          </label>
          <p className="setup-note">
            Usual value: 5. Requests scoring this or higher use the cloud model.
          </p>

          <label className="check" htmlFor="setup-ask-cloud-checkbox">
            <input
              id="setup-ask-cloud-checkbox"
              name="setupAskBeforeCloud"
              type="checkbox"
              disabled={disabled || !setup}
              checked={cloudPlannerAsk ?? (setup?.cloudPlannerAsk ?? true)}
              onChange={(event) => onCloudPlannerAskChange?.(event.target.checked)}
            />
            <span>Ask before sending a request to the cloud model</span>
          </label>
        </div>
      ) : null}
      </>
      ) : null}

      {sections.includes("execution") ? (
      <div className="planner-mode-group planner-mode-group-inline">
        <h3 id="execution-mode-title" className="planner-mode-title">
          Execution:
        </h3>
        <div className="planner-mode-switch" role="radiogroup" aria-labelledby="execution-mode-title">
          {execOptions.map((o) => (
            <button
              key={o.value}
              type="button"
              role="radio"
              aria-checked={execMode === o.value}
              className={execMode === o.value ? "planner-mode-btn is-active" : "planner-mode-btn"}
              disabled={disabled || previewDisabled}
              onClick={() => {
                if (o.value !== execMode) onPreviewChange(o.value === "simulation");
              }}
            >
              {o.label}
            </button>
          ))}
        </div>
      </div>
      ) : null}
    </section>
  );
}
