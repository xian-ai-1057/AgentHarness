import { useId, useRef } from "react";
import { COPY_LABELS, useCopy } from "../chat/copy.ts";
import { CopyIcon } from "../chat/icons.tsx";
import { CheckIcon } from "../Icons.tsx";
import { Modal } from "./Dialog.tsx";

/** 只顯示一次的密碼或金鑰，附複製按鈕。 */
export function IssuedSecret({
  title,
  secret,
  label,
  note,
  onClose,
}: {
  title: string;
  secret: string;
  label: string;
  note: string;
  onClose: () => void;
}) {
  const titleId = useId();
  const copyRef = useRef<HTMLButtonElement>(null);
  const [state, copy] = useCopy();
  return (
    <Modal
      onClose={onClose}
      className="confirm-dialog"
      labelledBy={titleId}
      initialFocus={copyRef}
    >
      <h2 id={titleId} className="dialog-title">
        {title}
      </h2>
      <div className="dialog-body">
        <div className="issued-password">
          <span className="sr-only">{label}：</span>
          <code className="mono issued-code">{secret}</code>
          <button
            ref={copyRef}
            type="button"
            className="btn btn-outline ch-btn-small"
            onClick={() => copy(secret)}
          >
            {state === "copied" ? (
              <CheckIcon size={14} />
            ) : (
              <CopyIcon size={14} />
            )}
            <span aria-live="polite">{COPY_LABELS[state]}</span>
          </button>
        </div>
        <p className="help issued-note">{note}</p>
      </div>
      <div className="dialog-actions">
        <button type="button" className="btn btn-accent" onClick={onClose}>
          完成
        </button>
      </div>
    </Modal>
  );
}
