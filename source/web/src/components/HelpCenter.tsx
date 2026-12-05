import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  HELP_MESSAGES,
  HELP_SECTIONS,
  helpItemText,
  type HelpBlock,
  type HelpItem,
  type HelpLink,
  type HelpMessage,
} from "../helpContent";
import type { SettingsCategory } from "./SettingsCenter";
import "./HelpCenter.css";

export interface HelpCenterProps {
  /** Opens another Settings tab (from "Open …" links in answers). */
  onOpenCategory: (category: SettingsCategory) => void;
  /** True while the Help tab is on screen: the search box takes focus. */
  active: boolean;
  /** Section or answer to open and scroll to (from an answer's "Show in Help" link), if any. */
  focusId?: string | null;
  /** Called once focusId has been shown. */
  onFocused?: () => void;
}

/** `code` and **bold** inside help text. Plain React nodes, no HTML strings. */
function renderInline(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(`[^`]+`|\*\*[^*]+\*\*)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let k = 0;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const tok = m[0];
    if (tok.startsWith("`")) out.push(<code key={k++}>{tok.slice(1, -1)}</code>);
    else out.push(<strong key={k++}>{tok.slice(2, -2)}</strong>);
    last = m.index + tok.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function CopyCode({ code }: { code: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="help-code">
      <code>{code}</code>
      <button
        type="button"
        className="help-code-copy"
        aria-label="Copy command"
        onClick={() => {
          if (!navigator.clipboard) return;
          void navigator.clipboard.writeText(code).then(() => {
            setCopied(true);
            window.setTimeout(() => setCopied(false), 1500);
          });
        }}
      >
        {copied ? "Copied" : "Copy"}
      </button>
    </div>
  );
}

function Block({ block }: { block: HelpBlock }) {
  if (typeof block === "string") return <p>{renderInline(block)}</p>;
  if ("steps" in block) {
    return (
      <ol className="help-steps">
        {block.steps.map((s, i) => (
          <li key={i}>{renderInline(s)}</li>
        ))}
      </ol>
    );
  }
  if ("list" in block) {
    return (
      <ul className="help-list">
        {block.list.map((s, i) => (
          <li key={i}>{renderInline(s)}</li>
        ))}
      </ul>
    );
  }
  return <CopyCode code={block.code} />;
}

function LinkButton({ link, onOpen }: { link: HelpLink; onOpen: (c: SettingsCategory) => void }) {
  return (
    <button type="button" className="help-link-btn" onClick={() => onOpen(link.category)}>
      {link.label} →
    </button>
  );
}

function Item({
  item,
  section,
  defaultOpen,
  onOpen,
}: {
  item: HelpItem;
  section?: string;
  defaultOpen: boolean;
  onOpen: (c: SettingsCategory) => void;
}) {
  return (
    <details id={section ? undefined : `help-item-${item.id}`} className="help-item" open={defaultOpen || undefined}>
      <summary>
        <span className="help-q">{item.q}</span>
        {section ? <span className="help-q-section">{section}</span> : null}
      </summary>
      <div className="help-a">
        {item.a.map((b, i) => (
          <Block key={i} block={b} />
        ))}
        {item.link ? <LinkButton link={item.link} onOpen={onOpen} /> : null}
      </div>
    </details>
  );
}

function MessagesTable({ rows, onOpen }: { rows: HelpMessage[]; onOpen: (c: SettingsCategory) => void }) {
  return (
    <div className="help-messages" role="table" aria-label="Messages and what to do">
      <div className="help-messages-row help-messages-head" role="row">
        <span role="columnheader">The app says</span>
        <span role="columnheader">What to do</span>
      </div>
      {rows.map((r) => (
        <div className="help-messages-row" role="row" key={r.message}>
          <span role="cell" className="help-messages-msg">
            “{r.message}”
          </span>
          <span role="cell">
            {r.fix}
            {r.link ? (
              <>
                {" "}
                <LinkButton link={r.link} onOpen={onOpen} />
              </>
            ) : null}
          </span>
        </div>
      ))}
    </div>
  );
}

const INDEX = HELP_SECTIONS.flatMap((s) => s.items.map((item) => ({ item, section: s, text: helpItemText(item) })));

/** Settings -> Help: searchable answers to how the app works and what to do when something fails. */
export function HelpCenter({ onOpenCategory, active, focusId, onFocused }: HelpCenterProps) {
  const [query, setQuery] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (active && !focusId) searchRef.current?.focus({ preventScroll: true });
  }, [active, focusId]);

  // Open Help at one section or answer: clear any search, open the answer, scroll to it, highlight it.
  useEffect(() => {
    if (!active || !focusId) return;
    setQuery("");
    const timer = window.setTimeout(() => {
      const root = rootRef.current;
      const el =
        root?.querySelector<HTMLElement>(`#help-item-${CSS.escape(focusId)}`) ??
        root?.querySelector<HTMLElement>(`#help-sec-${CSS.escape(focusId)}`);
      if (el) {
        if (el instanceof HTMLDetailsElement) el.open = true;
        el.scrollIntoView({ behavior: "smooth", block: "start" });
        el.classList.add("help-focused");
        window.setTimeout(() => el.classList.remove("help-focused"), 2400);
      }
      onFocused?.();
    }, 60);
    return () => window.clearTimeout(timer);
  }, [active, focusId, onFocused]);

  const words = useMemo(
    () =>
      query
        .toLowerCase()
        .split(/[^a-z0-9.@_-]+/)
        .filter((w) => w.length > 1),
    [query]
  );

  const results = useMemo(() => {
    if (words.length === 0) return null;
    const items = INDEX.filter((e) => words.every((w) => e.text.includes(w)));
    const messages = HELP_MESSAGES.filter((m) => {
      const t = `${m.message} ${m.fix}`.toLowerCase();
      return words.every((w) => t.includes(w));
    });
    return { items, messages };
  }, [words]);

  const jumpTo = (sectionId: string) => {
    rootRef.current?.querySelector(`#help-sec-${sectionId}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <div className="help-center" ref={rootRef}>
      <header className="help-head">
        <p className="help-sub">
          How the app works, how to set it up, and what to do when something goes wrong. Search, or pick a topic.
        </p>
        <div className="help-search">
          <input
            ref={searchRef}
            type="search"
            className="help-search-input"
            placeholder="Search help: for example “add contact”, “stuck transaction”, “PIN”"
            aria-label="Search help"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") setQuery("");
            }}
          />
          {query ? (
            <button type="button" className="help-search-clear" aria-label="Clear search" onClick={() => setQuery("")}>
              Clear
            </button>
          ) : null}
        </div>
      </header>

      {results ? (
        <section className="help-results" aria-live="polite">
          <p className="help-results-count">
            {results.items.length + results.messages.length === 0
              ? "No matches."
              : `${results.items.length} ${results.items.length === 1 ? "answer" : "answers"}${
                  results.messages.length ? ` and ${results.messages.length} ${results.messages.length === 1 ? "message" : "messages"}` : ""
                }`}
          </p>
          {results.items.map(({ item, section }) => (
            <Item key={item.id} item={item} section={section.title} defaultOpen={results.items.length <= 3} onOpen={onOpenCategory} />
          ))}
          {results.messages.length ? <MessagesTable rows={results.messages} onOpen={onOpenCategory} /> : null}
          {results.items.length + results.messages.length === 0 ? (
            <div className="help-empty">
              <p>Try fewer or simpler words, such as “contact”, “wallet”, “limit”, “Tor” or “model”.</p>
              <p>
                For details of a failed run, press <strong>Show details</strong> on the error or open{" "}
                <strong>What left this computer</strong> below the result.
              </p>
            </div>
          ) : null}
        </section>
      ) : (
        <>
          <nav className="help-topics" aria-label="Help topics">
            {HELP_SECTIONS.map((s) => (
              <button key={s.id} type="button" className="help-topic" onClick={() => jumpTo(s.id)}>
                <span className="help-topic-title">{s.title}</span>
                <span className="help-topic-blurb">{s.blurb}</span>
              </button>
            ))}
            <button type="button" className="help-topic" onClick={() => jumpTo("messages")}>
              <span className="help-topic-title">Messages and what to do</span>
              <span className="help-topic-blurb">What an error or stop message means and how to fix it.</span>
            </button>
          </nav>

          {HELP_SECTIONS.map((s) => (
            <section key={s.id} id={`help-sec-${s.id}`} className="help-section" aria-labelledby={`help-sec-title-${s.id}`}>
              <h3 id={`help-sec-title-${s.id}`} className="help-section-title">
                {s.title}
              </h3>
              <p className="help-section-blurb">{s.blurb}</p>
              {s.items.map((item) => (
                <Fragment key={item.id}>
                  <Item item={item} defaultOpen={false} onOpen={onOpenCategory} />
                </Fragment>
              ))}
            </section>
          ))}

          <section id="help-sec-messages" className="help-section" aria-labelledby="help-sec-title-messages">
            <h3 id="help-sec-title-messages" className="help-section-title">
              Messages and what to do
            </h3>
            <p className="help-section-blurb">
              When the app stops, nothing that you have not signed in your wallet is sent. These are the messages you
              are most likely to see.
            </p>
            <MessagesTable rows={HELP_MESSAGES} onOpen={onOpenCategory} />
          </section>
        </>
      )}
    </div>
  );
}
