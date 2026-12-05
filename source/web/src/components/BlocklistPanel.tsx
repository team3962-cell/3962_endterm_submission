import { forwardRef, useImperativeHandle, useState, type FormEvent } from "react";
import type { SettingsSectionHandle } from "../bridge";
import type { CloudSetupState } from "../types";

export interface BlocklistPanelProps {
  bridgeReady: boolean;
  runActive: boolean;
  setup: CloudSetupState | null;
}

const ETH_ADDR_RE = /^0x[0-9a-fA-F]{40}$/;

export function validateBlockedAddress(
  rawAddr: string,
  existing: string[],
  skip?: string
): { address: string } | { error: string } {
  const address = rawAddr.trim();
  if (!ETH_ADDR_RE.test(address)) return { error: "Address must be a 0x wallet address with 40 hex characters." };
  const low = address.toLowerCase();
  if (existing.some((a) => a.toLowerCase() === low && a.toLowerCase() !== skip?.toLowerCase())) {
    return { error: "That address is already on the blocklist." };
  }
  return { address };
}

const sameList = (a: string[], b: string[]) => a.length === b.length && a.every((x, i) => x === b[i]);

/** Wallet addresses a request may never contain. Edits are a draft until the Save at the bottom of Settings. */
export const BlocklistPanel = forwardRef<SettingsSectionHandle, BlocklistPanelProps>(function BlocklistPanel(
  { bridgeReady, runActive, setup },
  ref
) {
  const savedList = setup?.blocklist ?? [];
  const [draftList, setDraftList] = useState<string[] | null>(null);
  const list = draftList ?? savedList;

  const [newAddr, setNewAddr] = useState("");
  const [editingAddr, setEditingAddr] = useState<string | null>(null);
  const [editAddr, setEditAddr] = useState("");
  const [localNotice, setLocalNotice] = useState<{ ok: boolean; message: string } | null>(null);

  useImperativeHandle(
    ref,
    () => ({
      collect: () => {
        if (draftList === null || sameList(draftList, savedList)) return { changes: [] };
        const added = draftList.filter((a) => !savedList.includes(a));
        const removed = savedList.filter((a) => !draftList.includes(a));
        const parts = [
          added.length ? `added ${added.join(", ")}` : "",
          removed.length ? `removed ${removed.join(", ")}` : "",
        ].filter(Boolean);
        return {
          setup: { blocklist: draftList },
          changes: [`Blocklist: ${parts.join("; ") || "edited"}`],
          // Removing an address lets requests contain it again.
          loosened: removed.length > 0,
        };
      },
      reset: () => {
        setDraftList(null);
        setEditingAddr(null);
        setLocalNotice(null);
      },
    }),
    [draftList, savedList]
  );

  const submitList = (next: string[], action: "add" | "edit" | "remove") => {
    setDraftList(next);
    setLocalNotice(null);
    if (action === "add") setNewAddr("");
    else if (action === "edit") {
      setEditingAddr(null);
      setEditAddr("");
    }
  };

  const handleAdd = (event: FormEvent) => {
    event.preventDefault();
    const check = validateBlockedAddress(newAddr, list);
    if ("error" in check) {
      setLocalNotice({ ok: false, message: check.error });
      return;
    }
    submitList([...list, check.address], "add");
  };

  const handleSaveEdit = (event: FormEvent, original: string) => {
    event.preventDefault();
    const check = validateBlockedAddress(editAddr, list, original);
    if ("error" in check) {
      setLocalNotice({ ok: false, message: check.error });
      return;
    }
    submitList(list.map((a) => (a === original ? check.address : a)), "edit");
  };

  const handleRemove = (address: string) => {
    if (editingAddr === address) setEditingAddr(null);
    submitList(list.filter((a) => a !== address), "remove");
  };

  const disabled = !bridgeReady || runActive;
  const isPending = (address: string) => draftList !== null && !savedList.includes(address);

  return (
    <section className="card setup-card" aria-label="Blocklist">
      <p className="setup-note">
        Wallet addresses you never want to pay or give permission to. Kibo checks every step it would sign (send,
        approve, permit, swap) and stops it if one of these addresses is in it, whether you typed the address, named
        a contact who has it, or it came from a document or web page. Requests that only read about an address, such
        as checking whether it is valid or what it holds, still run. Add, edit or remove
        addresses here, then press Save at the bottom of Settings. The blocklist applies on every network.
      </p>

      <form className="kibo-inline-form kibo-add-token-form" onSubmit={handleAdd} aria-label="Add to blocklist">
        <label className="kibo-inline-field" htmlFor="bl-new-address">
          <span>Wallet address</span>
          <input
            id="bl-new-address"
            name="blNewAddress"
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

      {list.length === 0 ? (
        <p className="setup-note">No addresses are on the blocklist yet.</p>
      ) : (
        <div className="setup-grid" style={{ marginTop: "0.75rem" }}>
          {list.map((address) => {
            const isEditing = editingAddr === address;
            return (
              <div key={address} className="setup-field">
                {isEditing ? (
                  <form
                    className="kibo-inline-form kibo-add-token-form"
                    onSubmit={(e) => handleSaveEdit(e, address)}
                    aria-label={`Edit blocked address ${address}`}
                  >
                    <label className="kibo-inline-field">
                      <span>Wallet address</span>
                      <input
                        type="text"
                        className="mono"
                        aria-label="Edit blocked address"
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
                      onClick={() => setEditingAddr(null)}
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
                      <span className="mono" style={{ fontSize: "0.9rem" }}>
                        {address}
                      </span>
                      {isPending(address) ? <span className="kibo-unsaved-badge">Unsaved</span> : null}
                    </div>
                    <div className="setup-actions" style={{ marginTop: 0 }}>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={disabled}
                        onClick={() => {
                          setEditingAddr(address);
                          setEditAddr(address);
                          setLocalNotice(null);
                        }}
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        disabled={disabled}
                        onClick={() => handleRemove(address)}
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

      {draftList !== null && !sameList(draftList, savedList) ? (
        <p className="setup-note">Blocklist changes are not saved yet: press Save at the bottom of Settings.</p>
      ) : null}
      {runActive ? <p className="setup-note">The blocklist cannot be changed while a run is active.</p> : null}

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
