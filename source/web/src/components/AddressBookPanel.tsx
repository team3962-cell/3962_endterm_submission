import { forwardRef, useEffect, useImperativeHandle, useState, type FormEvent } from "react";
import type { SettingsSectionHandle } from "../bridge";
import { chainDisplayName } from "../state";
import type { CloudSetupState } from "../types";

export interface AddressBookPanelProps {
  bridgeReady: boolean;
  runActive: boolean;
  setup: CloudSetupState | null;
  /** The wallet's network: the panel shows and edits that network's own address book. */
  chainId: number | null;
}

const ETH_ADDR_RE = /^0x[0-9a-fA-F]{40}$/;
const ENS_LIKE_RE = /\.eth$/i;
const EMBEDDED_HEX_RE = /0x[0-9a-fA-F]+/i;
// Control chars, bidi controls (U+202A-202E, U+2066-2069, U+200E-200F, U+061C), and zero-width/invisible chars.
const FORBIDDEN_NAME_CHARS_RE =
  /[\u0000-\u001F\u007F-\u009F\u00AD\u061C\u200B-\u200F\u202A-\u202E\u2060-\u206F\uFEFF]/;
const MAX_CONTACT_NAME_LEN = 40;
const RESERVED_CONTACT_LABELS = new Set([
  "you",
  "your wallet",
  "me",
  "myself",
  "permit2",
  "uniswap",
  "uniswap v2",
  "uniswap_v2_router",
  "sushiswap",
  "sushiswap v2",
  "aave",
  "aave v3",
  "uniswap_universal_router",
  "uniswap universal router",
  "eth",
  "weth",
  "usdc",
  "usdt",
  "dai",
]);

function normalizeContactKey(name: string): string {
  return name.trim().normalize("NFKC").toLowerCase().replace(/\s+/g, " ");
}

export function validateEntry(
  rawName: string,
  rawAddr: string,
  existingNames: string[],
  skipName?: string,
  extraReservedLabels?: Iterable<string>
): { name: string; address: string } | { error: string } {
  const name = rawName.trim();
  const address = rawAddr.trim();
  if (!name) {
    return { error: "Contact name cannot be empty." };
  }
  if (/[\r\n\0]/.test(name) || name.length > MAX_CONTACT_NAME_LEN) {
    return { error: `Contact name must be a single line up to ${MAX_CONTACT_NAME_LEN} characters.` };
  }
  if (FORBIDDEN_NAME_CHARS_RE.test(name)) {
    return { error: "Contact name cannot contain control, bidi, or invisible characters." };
  }
  if (name.toLowerCase().startsWith("0x") || EMBEDDED_HEX_RE.test(name)) {
    return { error: "Contact name cannot contain a 0x hex string." };
  }
  if (ENS_LIKE_RE.test(name)) {
    return { error: "Contact name cannot be an ENS (.eth) name." };
  }
  const norm = normalizeContactKey(name);
  if (RESERVED_CONTACT_LABELS.has(norm)) {
    return { error: `"${name}" is a reserved label and cannot be used as a contact name.` };
  }
  if (extraReservedLabels) {
    for (const label of extraReservedLabels) {
      if (normalizeContactKey(label) === norm) {
        return { error: `"${name}" is a reserved label and cannot be used as a contact name.` };
      }
    }
  }
  const skipNorm = skipName ? normalizeContactKey(skipName) : undefined;
  if (
    existingNames.some((n) => {
      const k = normalizeContactKey(n);
      return k === norm && k !== skipNorm;
    })
  ) {
    return { error: `A contact named "${name}" already exists.` };
  }
  if (!ETH_ADDR_RE.test(address)) {
    return { error: "Address must be a 0x wallet address with 40 hex characters." };
  }
  return { name, address };
}

function sameBook(a: Record<string, string>, b: Record<string, string>): boolean {
  const ka = Object.keys(a);
  return ka.length === Object.keys(b).length && ka.every((k) => b[k] === a[k]);
}

/** Contacts for the wallet's network. Edits are a draft until the Save at the bottom of Settings. */
export const AddressBookPanel = forwardRef<SettingsSectionHandle, AddressBookPanelProps>(function AddressBookPanel(
  { bridgeReady, runActive, setup, chainId },
  ref
) {
  // Each network (Anvil, Sepolia) has its own book when the settings list one for it.
  const perNetwork = chainId !== null ? setup?.addressBooks?.[String(chainId)] : undefined;
  const savedBook = perNetwork ?? setup?.addressBook ?? {};
  const networkName = chainId !== null ? chainDisplayName(chainId) : null;
  // The draft book (null: no edits). Dropped when the network changes.
  const [draftBook, setDraftBook] = useState<Record<string, string> | null>(null);
  useEffect(() => {
    setDraftBook(null);
  }, [chainId]);
  const serverBook = draftBook ?? savedBook;
  const entries = Object.entries(serverBook);

  const [newName, setNewName] = useState("");
  const [newAddr, setNewAddr] = useState("");
  const [editingKey, setEditingKey] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [editAddr, setEditAddr] = useState("");
  const [localNotice, setLocalNotice] = useState<{ ok: boolean; message: string } | null>(null);

  useImperativeHandle(
    ref,
    () => ({
      collect: () => {
        if (draftBook === null || sameBook(draftBook, savedBook)) return { changes: [] };
        const added = Object.keys(draftBook).filter((k) => !(k in savedBook));
        const removed = Object.keys(savedBook).filter((k) => !(k in draftBook));
        const edited = Object.keys(draftBook).filter((k) => k in savedBook && savedBook[k] !== draftBook[k]);
        const parts = [
          added.length ? `added ${added.join(", ")}` : "",
          edited.length ? `changed ${edited.join(", ")}` : "",
          removed.length ? `removed ${removed.join(", ")}` : "",
        ].filter(Boolean);
        return {
          setup: { addressBook: draftBook, ...(chainId !== null ? { addressBookChainId: chainId } : {}) },
          changes: [`Address book${networkName ? ` (${networkName})` : ""}: ${parts.join("; ") || "edited"}`],
        };
      },
      reset: () => {
        setDraftBook(null);
        setEditingKey(null);
        setLocalNotice(null);
      },
    }),
    [draftBook, savedBook, chainId, networkName]
  );

  const submitBook = (nextBook: Record<string, string>, action: "add" | "edit" | "remove") => {
    setDraftBook(nextBook);
    setLocalNotice(null);
    if (action === "add") {
      setNewName("");
      setNewAddr("");
    } else if (action === "edit") {
      setEditingKey(null);
      setEditName("");
      setEditAddr("");
    }
  };

  const tokenSymbols = Object.values(setup?.tokens ?? {})
    .flat()
    .map((t) => t.symbol);

  const handleAdd = (event: FormEvent) => {
    event.preventDefault();
    const check = validateEntry(newName, newAddr, Object.keys(serverBook), undefined, tokenSymbols);
    if ("error" in check) {
      setLocalNotice({ ok: false, message: check.error });
      return;
    }
    submitBook({ ...serverBook, [check.name]: check.address }, "add");
  };

  const startEdit = (name: string, address: string) => {
    setEditingKey(name);
    setEditName(name);
    setEditAddr(address);
    setLocalNotice(null);
  };

  const handleSaveEdit = (event: FormEvent, originalName: string) => {
    event.preventDefault();
    const check = validateEntry(editName, editAddr, Object.keys(serverBook), originalName, tokenSymbols);
    if ("error" in check) {
      setLocalNotice({ ok: false, message: check.error });
      return;
    }
    const nextBook: Record<string, string> = {};
    for (const [k, v] of entries) {
      if (k === originalName) {
        nextBook[check.name] = check.address;
      } else {
        nextBook[k] = v;
      }
    }
    submitBook(nextBook, "edit");
  };

  const handleRemove = (name: string) => {
    const nextBook: Record<string, string> = {};
    for (const [k, v] of entries) {
      if (k !== name) {
        nextBook[k] = v;
      }
    }
    if (editingKey === name) {
      setEditingKey(null);
    }
    submitBook(nextBook, "remove");
  };

  const disabled = !bridgeReady || runActive;
  const isPending = (name: string) => draftBook !== null && savedBook[name] !== draftBook[name];

  return (
    <section className="card setup-card" aria-label="Address book">
      <p className="setup-note">
        Saved contacts let you refer to people by name in your requests. Add, edit or remove contacts
        here, then press Save at the bottom of Settings to write them to your address book file.
        {perNetwork && networkName
          ? ` These are your ${networkName} contacts; switch networks to see the other network's book.`
          : networkName
            ? ` ${networkName} uses the shared address book.`
            : " Connect a wallet to see the book for its network."}
      </p>

      <form className="kibo-inline-form kibo-add-token-form" onSubmit={handleAdd} aria-label="Add contact">
        <label className="kibo-inline-field" htmlFor="ab-new-name">
          <span>Contact name</span>
          <input
            id="ab-new-name"
            name="abNewName"
            type="text"
            placeholder="e.g. Alice"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            disabled={disabled}
            maxLength={40}
          />
        </label>
        <label className="kibo-inline-field" htmlFor="ab-new-address">
          <span>Wallet address</span>
          <input
            id="ab-new-address"
            name="abNewAddress"
            type="text"
            className="mono"
            placeholder="0x..."
            value={newAddr}
            onChange={(e) => setNewAddr(e.target.value)}
            disabled={disabled}
            maxLength={66}
          />
        </label>
        <button type="submit" className="btn btn-primary btn-sm kibo-inline-submit" disabled={disabled}>
          Add
        </button>
      </form>

      {entries.length === 0 ? (
        <p className="setup-note">No contacts saved yet.</p>
      ) : (
        <div className="setup-grid" style={{ marginTop: "0.75rem" }}>
          {entries.map(([name, address]) => {
            const isEditing = editingKey === name;
            return (
              <div key={name} className="setup-field">
                {isEditing ? (
                  <form
                    className="kibo-inline-form kibo-add-token-form"
                    onSubmit={(e) => handleSaveEdit(e, name)}
                    aria-label={`Edit contact ${name}`}
                  >
                    <label className="kibo-inline-field">
                      <span>Contact name</span>
                      <input
                        type="text"
                        aria-label="Edit contact name"
                        value={editName}
                        onChange={(e) => setEditName(e.target.value)}
                        disabled={disabled}
                        maxLength={40}
                      />
                    </label>
                    <label className="kibo-inline-field">
                      <span>Wallet address</span>
                      <input
                        type="text"
                        className="mono"
                        aria-label="Edit contact address"
                        value={editAddr}
                        onChange={(e) => setEditAddr(e.target.value)}
                        disabled={disabled}
                        maxLength={66}
                      />
                    </label>
                    <button type="submit" className="btn btn-primary btn-sm kibo-inline-submit" disabled={disabled}>
                      Done
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm kibo-inline-submit"
                      disabled={disabled}
                      onClick={() => setEditingKey(null)}
                    >
                      Cancel
                    </button>
                  </form>
                ) : (
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: "0.75rem",
                      flexWrap: "wrap",
                    }}
                  >
                    <div>
                      <strong>{name}</strong>
                      {isPending(name) ? <span className="kibo-unsaved-badge">Unsaved</span> : null}
                      <div className="mono" style={{ fontSize: "0.85rem", opacity: 0.85 }}>
                        {address}
                      </div>
                    </div>
                    <div className="setup-actions" style={{ marginTop: 0 }}>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={disabled}
                        onClick={() => startEdit(name, address)}
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        disabled={disabled}
                        onClick={() => handleRemove(name)}
                      >
                        Remove
                      </button>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {draftBook !== null && !sameBook(draftBook, savedBook) ? (
        <p className="setup-note">Contact changes are not saved yet: press Save at the bottom of Settings.</p>
      ) : null}
      {runActive ? (
        <p className="setup-note">Address book cannot be changed while a run is active.</p>
      ) : null}

      {localNotice ? (
        <div
          className={`setup-result ${localNotice.ok ? "ok" : "err"}`}
          role={localNotice.ok ? "status" : "alert"}
          style={{ marginTop: "0.75rem" }}
        >
          {localNotice.message}
        </div>
      ) : null}
    </section>
  );
});
