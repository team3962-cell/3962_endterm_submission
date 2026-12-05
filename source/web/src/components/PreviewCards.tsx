import type { PreviewCardState } from "../types";
import { ApprovalCard } from "./ApprovalCard";

export interface PreviewCardsProps {
  cards: PreviewCardState[];
  totals: string[];
  isDone: boolean;
}

function PreviewCardItem({ card }: { card: PreviewCardState }) {
  return (
    <li className="preview-card-list-item">
      <ApprovalCard
        request={{
          id: card.id,
          kind: card.kind,
          chainId: card.chainId,
          fallbackSummary: card.fallbackSummary,
          summary: card.summary,
          extraDisplay: card.extraDisplay,
          displayNames: card.displayNames,
          walletPreview: card.walletPreview,
          rawJson: card.rawJson,
          autoApproved: false,
          phase: "awaiting_user",
          receivedAt: card.receivedAt,
        }}
        displayNames={card.displayNames}
        previewStep={card.step}
        receivedAt={card.receivedAt}
      />
    </li>
  );
}

export function PreviewCards({ cards, totals, isDone }: PreviewCardsProps) {
  if (cards.length === 0 && !isDone) {
    return null;
  }

  return (
    <div className="preview-cards-stack" aria-label="Preview steps">
      {cards.length > 0 ? (
        <ol className="preview-cards-list">
          {cards.map((card) => (
            <PreviewCardItem key={card.id} card={card} />
          ))}
        </ol>
      ) : null}

      {isDone ? (
        <section className="card preview-totals-card" aria-label="Preview totals">
          <p className="preview-complete-msg" role="note">
            Preview complete. Nothing was signed or sent.
          </p>
          {totals.length > 0 ? (
            <ul className="summary-lines">
              {totals.map((line, idx) => (
                <li key={`${idx}-${line}`}>{line}</li>
              ))}
            </ul>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
