import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { IconButton } from "./Button";

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

interface DialogProps {
  title: string;
  onClose: () => void;
  children: ReactNode;
  /** Pinned under the scrolling body: the dialog's buttons. */
  footer?: ReactNode;
  /** `large`: about 80vw × 70vh (an expanded text field); `wide`: a working form (the table editor). Full screen on phones. */
  size?: "wide" | "large";
  /** Focused on open instead of the first control of the body. */
  initialFocus?: RefObject<HTMLElement | null>;
  /** Replaces the default focus return (to the control that opened the dialog) when the dialog closes. */
  onRestoreFocus?: () => void;
  /** A click on the dimmed page closes the dialog (only where closing loses nothing). */
  dismissOnScrim?: boolean;
  describedBy?: string;
  className?: string;
}

/**
 * A modal dialog of the editors (an expanded text field, the table editor), the same contract as the other modal
 * layers (UnsavedChangesGuard, ComposerPalette, SidePanel sheets): `role="dialog"` + `aria-modal`, named by its title,
 * focus moves in on open, Tab stays inside, Esc closes, focus returns to where it was. Rendered into `body`, above the
 * expanded editor; the page's own shortcuts wait while it is open.
 */
export function Dialog({
  title,
  onClose,
  children,
  footer,
  size = "wide",
  initialFocus,
  onRestoreFocus,
  dismissOnScrim = false,
  describedBy,
  className,
}: DialogProps) {
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  // Captured at the first render, before anything inside takes the focus.
  const [opener] = useState(() => (document.activeElement instanceof HTMLElement ? document.activeElement : null));
  const restore = useRef(onRestoreFocus);
  restore.current = onRestoreFocus;

  useEffect(() => {
    const first = dialogRef.current?.querySelector(".modal__body")?.querySelector<HTMLElement>(FOCUSABLE);
    (initialFocus?.current ?? first ?? dialogRef.current)?.focus();
    return () => {
      if (restore.current) restore.current();
      else if (opener && opener !== document.body && opener.isConnected) opener.focus();
    };
    // The opener and the initial focus belong to the moment the dialog opened.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    // The page's shortcuts (⌘K, «/», Esc of the expanded editor or a panel) wait while the dialog is open.
    event.stopPropagation();
    if (event.key === "Escape") {
      if (event.defaultPrevented) return;
      event.preventDefault();
      onClose();
      return;
    }
    if (event.key !== "Tab") return;
    const items = Array.from(dialogRef.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? []);
    const first = items[0];
    const last = items[items.length - 1];
    if (!first || !last) return;
    if (event.shiftKey && (document.activeElement === first || document.activeElement === dialogRef.current)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  return createPortal(
    <div
      className="modal"
      onMouseDown={(event) => {
        if (dismissOnScrim && event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        className={["modal__dialog", `modal__dialog--${size}`, className ?? ""].filter(Boolean).join(" ")}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={describedBy}
        tabIndex={-1}
        onKeyDown={onKeyDown}
      >
        <div className="modal__head">
          <h2 id={titleId} className="modal__title">
            {title}
          </h2>
          <IconButton icon="close" label={`Закрыть: ${title}`} size="sm" onClick={onClose} />
        </div>
        <div className="modal__body">{children}</div>
        {footer ? <div className="modal__foot">{footer}</div> : null}
      </div>
    </div>,
    document.body,
  );
}
