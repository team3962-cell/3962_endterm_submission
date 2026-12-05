import { useState, type ReactNode } from "react";

/** The four first-run choices. Every one can be changed later in Settings. */
export interface WelcomeChoices {
  chainId: 31337 | 11155111 | 1;
  planner: "local" | "cloud";
  reader: "local" | "cloud";
  network: "tor" | "direct";
}

export interface WelcomeWizardProps {
  /** The app's settings have arrived after the PIN (the wizard starts from them). */
  ready: boolean;
  initial: WelcomeChoices;
  /** A cloud model with a saved API key or OA chat ticket exists; planning and reading both use it. */
  cloudReady: boolean;
  /** That model, for the "ready" line (e.g. "Google (Gemini) · gemini-3.8-flash"). */
  cloudReadyLabel?: string | null;
  /** The Settings "Cloud model setup" panel (Normal API / OA chat), shown when Cloud is picked. */
  cloudSetupPanel: ReactNode;
  /** Tor status from the backend: true connected, false not reachable, undefined not checked yet. */
  torOk?: boolean;
  /** Save the choices; returns an error message, or null when they were sent. */
  onFinish: (choices: WelcomeChoices) => string | null;
  /** Keep the current settings and go on. */
  onSkip: () => void;
}

type Key = keyof WelcomeChoices;

type Option = {
  value: WelcomeChoices[Key];
  label: string;
  tag: string;
  body: string;
  disabledNote?: string | null;
};

type Question = {
  key: Key;
  nav: string;
  title: string;
  lead: string;
  options: Option[];
};

const VALUE_LABEL: Record<Key, Record<string, string>> = {
  chainId: {
    "11155111": "Sepolia (public testnet)",
    "31337": "Anvil (local test chain)",
    "1": "Ethereum mainnet (real money)",
  },
  planner: { local: "Local model", cloud: "Cloud model" },
  reader: { local: "On this computer", cloud: "Cloud model" },
  network: { tor: "Through Tor", direct: "My own IP" },
};

/** First-run setup shown once, right after the first pincode is set. Styled like the Settings window. */
export function WelcomeWizard({
  ready,
  initial,
  cloudReady,
  cloudReadyLabel = null,
  cloudSetupPanel,
  torOk,
  onFinish,
  onSkip,
}: WelcomeWizardProps) {
  // 0 = welcome, 1..4 = questions, 5 = review.
  const [step, setStep] = useState(0);
  const [visited, setVisited] = useState(0);
  const [choices, setChoices] = useState<WelcomeChoices>(() => ({
    ...initial,
    planner: initial.planner === "cloud" && !cloudReady ? "local" : initial.planner,
    reader: initial.reader === "cloud" && !cloudReady ? "local" : initial.reader,
  }));
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const questions: Question[] = [
    {
      key: "chainId",
      nav: "Network",
      title: "Which network?",
      lead: "Start on a test network unless you mean to move real money. Your wallet is asked to switch to this one after it connects.",
      options: [
        {
          value: 11155111,
          label: "Sepolia",
          tag: "Public testnet",
          body: "The public Ethereum test network. Test ETH comes from a faucet; nothing here is real money.",
        },
        {
          value: 31337,
          label: "Anvil",
          tag: "On this computer",
          body: "A local test chain on 127.0.0.1:8545 with pre-funded test accounts. Anvil must be running.",
        },
        {
          value: 1,
          label: "Mainnet",
          tag: "Real money",
          body: "Ethereum mainnet. Every transfer, swap and approval moves real funds and pays real fees, and cannot be undone.",
        },
      ],
    },
    {
      key: "planner",
      nav: "Planner",
      title: "Who plans your requests?",
      lead: "The planner turns what you type into steps. It never holds your keys, and every step is checked before you sign.",
      options: [
        {
          value: "local",
          label: "Local",
          tag: "Most private",
          body: "The model on this computer, served by llama-server. Your request never leaves this computer. llama-server must be running.",
        },
        {
          value: "cloud",
          label: "Cloud",
          tag: "Faster",
          body: "Gemini, OpenAI, Claude, Grok or OA chat. The model gets your request with names, addresses and amounts replaced by placeholders.",
        },
      ],
    },
    {
      key: "reader",
      nav: "Document reader",
      title: "Who reads your documents?",
      lead: "When a request uses an attached file or a web page, a model reads it to find the amount, address or answer.",
      options: [
        {
          value: "local",
          label: "Local",
          tag: "Most private",
          body: "Documents and web pages are read by the local model. Nothing you attach leaves this computer.",
        },
        {
          value: "cloud",
          label: "Cloud",
          tag: "Better on long files",
          body: "The visible text of the document or page, after hidden-text filtering and masking, is sent to the cloud model.",
        },
      ],
    },
    {
      key: "network",
      nav: "Internet",
      title: "How should Kibo reach the internet?",
      lead: "This covers RPC nodes, model providers and web pages. Your wallet extension makes its own connections.",
      options: [
        {
          value: "tor",
          label: "Tor",
          tag: torOk === true ? "Tor connected" : torOk === false ? "Tor not running" : "Most private",
          body:
            "Providers and websites don't see your IP address. Slower. If a site blocks Tor, Kibo asks before using your own IP." +
            (torOk === false ? " Start Tor (the launcher does this) before sending requests." : ""),
        },
        {
          value: "direct",
          label: "My own IP",
          tag: "Fastest",
          body: "Requests go straight out. RPC nodes, model providers and websites can see your IP address.",
        },
      ],
    },
  ];

  const total = questions.length;
  const reviewStep = total + 1;
  const current = step >= 1 && step <= total ? questions[step - 1] : null;
  const navItems = ["Welcome", ...questions.map((q) => q.nav), "Review"];

  // Cloud picked on this step: it needs a cloud model with a saved key or ticket before going on.
  const cloudStep = current !== null && (current.key === "planner" || current.key === "reader");
  const cloudPicked = cloudStep && current !== null && choices[current.key] === "cloud";
  const blockedOnCloud = cloudPicked && !cloudReady;

  const go = (next: number) => {
    setStep(next);
    setVisited((v) => Math.max(v, next));
    setError(null);
  };

  const choose = (key: Key, value: WelcomeChoices[Key]) => {
    setChoices((prev) => ({ ...prev, [key]: value }) as WelcomeChoices);
    setError(null);
  };

  const finish = () => {
    if (saving) return;
    if ((choices.planner === "cloud" || choices.reader === "cloud") && !cloudReady) {
      setError("Cloud is chosen but no cloud model is set up. Save a key or ticket, or choose Local.");
      return;
    }
    setSaving(true);
    const problem = onFinish(choices);
    if (problem) {
      setSaving(false);
      setError(problem);
    }
  };

  const title = step === 0 ? "Welcome to Kibo" : current ? current.title : "Review and start";

  return (
    <div className="kibo-settings-overlay-modal kibo-onboard" aria-busy={!ready}>
      <nav className="kibo-settings-overlay-nav kibo-onboard-nav" aria-label="Setup steps">
        <div className="kibo-settings-overlay-nav-head">
          <span>SETUP</span>
        </div>
        <div className="kibo-settings-overlay-nav-list">
          {navItems.map((label, i) => (
            <button
              key={label}
              type="button"
              className={
                step === i
                  ? "kibo-settings-overlay-nav-btn kibo-settings-overlay-nav-btn-active"
                  : "kibo-settings-overlay-nav-btn"
              }
              aria-current={step === i ? "step" : undefined}
              disabled={!ready || i > visited}
              onClick={() => go(i)}
            >
              <span className="kibo-onboard-nav-num">{i === 0 ? "•" : i === reviewStep ? "✓" : i}</span>
              {label}
            </button>
          ))}
        </div>
        <div className="kibo-settings-overlay-nav-footer">
          <button type="button" className="btn btn-ghost btn-sm" onClick={onSkip} disabled={!ready || saving}>
            Skip, keep defaults
          </button>
        </div>
      </nav>

      <div className="kibo-settings-overlay-body">
        <div className="kibo-settings-scroll">
          <div className="kibo-settings-center kibo-onboard-center">
            {step > 0 && step <= total ? (
              <span className="kibo-onboard-step">
                Step {step} of {total}
              </span>
            ) : null}
            <h1 id="kibo-welcome-title" className="kibo-settings-title">
              {ready ? title : "Pincode set"}
            </h1>

            {!ready ? (
              <section className="card setup-card">
                <p className="setup-note">Opening your settings…</p>
              </section>
            ) : step === 0 ? (
              <section className="card setup-card kibo-onboard-card">
                <h2 className="kibo-static-card-title">Your pincode is set</h2>
                <p className="setup-note">
                  Four quick choices and you're in. You can change any of them later in Settings.
                </p>
                <ol className="kibo-onboard-list">
                  {questions.map((q) => (
                    <li key={q.key}>
                      <strong>{q.nav}</strong>
                      <span>{q.title}</span>
                    </li>
                  ))}
                </ol>
              </section>
            ) : current ? (
              <>
                <p className="setup-note kibo-onboard-lead">{current.lead}</p>
                <section className="card setup-card kibo-onboard-card">
                  <div
                    className={
                      current.options.length === 3 ? "kibo-onboard-options kibo-onboard-options-3" : "kibo-onboard-options"
                    }
                    role="radiogroup"
                    aria-labelledby="kibo-welcome-title"
                  >
                    {current.options.map((o) => {
                      const active = choices[current.key] === o.value;
                      const disabled = Boolean(o.disabledNote);
                      return (
                        <button
                          key={String(o.value)}
                          type="button"
                          role="radio"
                          aria-checked={active}
                          disabled={disabled}
                          className={
                            "kibo-onboard-option" +
                            (active ? " kibo-onboard-option-active" : "") +
                            (disabled ? " kibo-onboard-option-disabled" : "")
                          }
                          onClick={() => choose(current.key, o.value)}
                        >
                          <span className="kibo-onboard-option-head">
                            <span className="kibo-onboard-radio" aria-hidden="true" />
                            <span className="kibo-onboard-option-name">{o.label}</span>
                            <span className="kibo-onboard-tag">{o.tag}</span>
                          </span>
                          <span className="kibo-onboard-option-body">{o.body}</span>
                          {o.disabledNote ? (
                            <span className="kibo-onboard-option-note">{o.disabledNote}</span>
                          ) : null}
                        </button>
                      );
                    })}
                  </div>
                </section>
                {cloudPicked ? <div className="kibo-onboard-cloud-panel">{cloudSetupPanel}</div> : null}
              </>
            ) : (
              <>
                <p className="setup-note kibo-onboard-lead">
                  This is how Kibo will start. Change anything now, or later in Settings.
                </p>
                <section className="card setup-card kibo-onboard-card">
                  <h2 className="kibo-static-card-title">Your choices</h2>
                  <dl className="kibo-onboard-summary">
                    {questions.map((q, i) => (
                      <div key={q.key} className="kibo-onboard-summary-row">
                        <dt>{q.nav}</dt>
                        <dd>
                          {VALUE_LABEL[q.key][String(choices[q.key])]}
                          {choices[q.key] === "cloud" && cloudReadyLabel ? (
                            <span className="kibo-onboard-summary-sub">{cloudReadyLabel}</span>
                          ) : null}
                        </dd>
                        <button type="button" className="btn btn-ghost btn-sm" onClick={() => go(i + 1)}>
                          Change
                        </button>
                      </div>
                    ))}
                  </dl>
                </section>
                {error ? (
                  <p className="kibo-onboard-error" role="alert">
                    {error}
                  </p>
                ) : null}
              </>
            )}
          </div>
        </div>

        <div className="kibo-settings-save-footer kibo-onboard-footer">
          {blockedOnCloud ? (
            <span className="kibo-onboard-footer-hint">Save a key or ticket to continue, or choose Local.</span>
          ) : null}
          {step > 0 ? (
            <button type="button" className="btn btn-secondary" onClick={() => go(step - 1)} disabled={saving}>
              Back
            </button>
          ) : null}
          {step < reviewStep ? (
            <button
              type="button"
              className="btn btn-primary kibo-settings-save-btn"
              onClick={() => go(step + 1)}
              disabled={!ready || blockedOnCloud}
            >
              {step === 0 ? "Let's set up" : "Next"}
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-primary kibo-settings-save-btn"
              onClick={finish}
              disabled={saving}
            >
              {saving ? "Saving..." : "Start Kibo"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
