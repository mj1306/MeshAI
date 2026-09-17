import { useEffect, useState } from "react";

export function ConfirmButton({
  label,
  confirmLabel = "Sure?",
  onConfirm,
  disabled,
  compact,
}: {
  label: string;
  confirmLabel?: string;
  onConfirm: () => void;
  disabled?: boolean;
  compact?: boolean;
}) {
  const [armed, setArmed] = useState(false);

  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 2500);
    return () => clearTimeout(t);
  }, [armed]);

  return (
    <button
      type="button"
      className={compact ? "console-item-delete" : "console-button console-button--quiet console-button--danger"}
      data-armed={armed}
      disabled={disabled}
      aria-label={armed ? confirmLabel : label}
      title={armed ? "Click again to confirm" : label === "×" ? "Delete" : undefined}
      onBlur={() => setArmed(false)}
      onClick={(e) => {
        e.stopPropagation();
        if (!armed) {
          setArmed(true);
          return;
        }
        setArmed(false);
        onConfirm();
      }}
    >
      {armed ? confirmLabel : label}
    </button>
  );
}
