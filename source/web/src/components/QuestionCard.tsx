import { useEffect, useRef, useState } from "react";
import { annotateAddressesWithNames, cleanPastedText, renderTimeMarkers, unescapeAngleBrackets } from "../state";
import type { QuestionState } from "../types";
import { PasteConfirmDialog } from "./PasteConfirmDialog";

export interface QuestionCardProps {
  question: QuestionState;
  onAnswer: (id: string, value: string, text?: string) => void;
  displayNames?: Record<string, string>;
}

const CLOUD_PROMPT_PREFIX = "Use the cloud model for this request?\n\n";
const MAX_ANSWER_CHARS = 500;

interface PendingAnswerPaste {
  text: string;
  start: number;
  end: number;
}

export function QuestionCard({
  question,
  onAnswer,
  displayNames,
}: QuestionCardProps) {
  const [answerText, setAnswerText] = useState("");
  const [pendingPaste, setPendingPaste] = useState<PendingAnswerPaste | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    setAnswerText("");
    setPendingPaste(null);
  }, [question.id]);

  useEffect(() => {
    document.getElementById("question")?.scrollIntoView({ block: "nearest" });
  }, [question.id]);

  const isCloudPrompt = question.text.startsWith(CLOUD_PROMPT_PREFIX);
  const heading = isCloudPrompt
    ? "Use the cloud model for this request?"
    : "Question";
  const body = isCloudPrompt
    ? question.text.slice(CLOUD_PROMPT_PREFIX.length)
    : question.text;
  const isTextInput = question.input === "text";
  // Trim only the value that will be sent. Trimming each keystroke deletes a
  // trailing space before the next word can be typed.
  const trimmedAnswer = cleanPastedText(answerText).trim();
  const canSubmitAnswer =
    trimmedAnswer.length >= 1 &&
    trimmedAnswer.length <= MAX_ANSWER_CHARS &&
    answerText.length <= MAX_ANSWER_CHARS;

  const handleSubmitTextAnswer = () => {
    if (!canSubmitAnswer) return;
    onAnswer(question.id, "__text__", trimmedAnswer);
  };

  const handlePaste = (e: React.ClipboardEvent<HTMLInputElement>) => {
    e.preventDefault();
    const raw = e.clipboardData?.getData("text") ?? "";
    const cleaned = cleanPastedText(raw);
    if (!cleaned) return;
    const el = e.currentTarget;
    const start = el.selectionStart ?? answerText.length;
    const end = el.selectionEnd ?? answerText.length;
    setPendingPaste({ text: cleaned, start, end });
  };

  const handleDrop = (e: React.DragEvent<HTMLInputElement>) => {
    e.preventDefault();
    const raw = e.dataTransfer?.getData("text") ?? "";
    const cleaned = cleanPastedText(raw);
    if (!cleaned) return;
    const el = e.currentTarget;
    const start = el.selectionStart ?? answerText.length;
    const end = el.selectionEnd ?? answerText.length;
    setPendingPaste({ text: cleaned, start, end });
  };

  const handleAcceptPaste = () => {
    if (!pendingPaste) return;
    const start = Math.max(0, Math.min(pendingPaste.start, answerText.length));
    const end = Math.max(start, Math.min(pendingPaste.end, answerText.length));
    const merged = `${answerText.slice(0, start)}${pendingPaste.text}${answerText.slice(end)}`;
    setAnswerText(merged.slice(0, MAX_ANSWER_CHARS));
    setPendingPaste(null);
    window.setTimeout(() => {
      inputRef.current?.focus();
    }, 0);
  };

  const handleCancelPaste = () => {
    setPendingPaste(null);
    window.setTimeout(() => {
      inputRef.current?.focus();
    }, 0);
  };

  return (
    <div className="scs-feed-row">
      <div className="kibo-status-circle scs-status-active" aria-hidden="true">
        <span className="kibo-dots-trio">
          <span className="scs-loader-dot" />
          <span className="scs-loader-dot" />
          <span className="scs-loader-dot" />
        </span>
      </div>

      <section
        id="question"
        className="kibo-clarification-card"
        aria-labelledby="question-heading"
        aria-live="polite"
      >
        <h2 id="question-heading">{heading}</h2>
        <p id="question-text" className="question-text">
          {annotateAddressesWithNames(
            renderTimeMarkers(unescapeAngleBrackets(body), question.receivedAt),
            displayNames
          )}
        </p>
        {isTextInput ? (
          <div className="question-text-input-area">
            <div className="composer-label-row"><label htmlFor="question-answer-input">Your answer</label><span className="char-counter">{answerText.length} / {MAX_ANSWER_CHARS} chars</span></div>
            <input
              ref={inputRef}
              id="question-answer-input"
              name="questionAnswer"
              type="text"
              className="question-answer-input"
              maxLength={MAX_ANSWER_CHARS}
              value={answerText}
              onChange={(e) => setAnswerText(e.target.value.slice(0, MAX_ANSWER_CHARS))}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  handleSubmitTextAnswer();
                }
              }}
              onPaste={handlePaste}
              onDrop={handleDrop}
              placeholder="Type the missing detail..."
            />
            <div id="question-options" className="question-options">
              <button
                id="question-answer-btn"
                type="button"
                className="btn btn-primary"
                disabled={!canSubmitAnswer}
                onClick={handleSubmitTextAnswer}
              >
                Answer
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => onAnswer(question.id, "Cancel request")}
              >
                Cancel request
              </button>
            </div>
            {pendingPaste ? (
              <PasteConfirmDialog
                text={pendingPaste.text}
                note="Pasted text becomes part of your answer. Read all of it before you accept."
                onAccept={handleAcceptPaste}
                onCancel={handleCancelPaste}
              />
            ) : null}
          </div>
        ) : (
          <>
            <p className="scs-option-caption">Select one of the options</p>
            <div id="question-options" className="question-options scs-option-list">
              {question.options.map((opt) => (
                <div key={opt} className="kibo-option-card">
                  <button
                    type="button"
                    className="kibo-option-main"
                    onClick={() => onAnswer(question.id, opt)}
                  >
                    <span className="kibo-option-checkbox" aria-hidden="true" />
                    <span className="kibo-option-label">
                      {annotateAddressesWithNames(opt, displayNames)}
                    </span>
                  </button>
                </div>
              ))}
            </div>
          </>
        )}
      </section>
    </div>
  );
}
