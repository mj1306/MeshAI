import { useEffect, useState } from "react";
import { setToolEnabled } from "./api";

// on/off switch for one tool. flips right away, rolls back if the save fails
export function ToolToggle({
  name,
  on,
  disabled,
  onChange,
}: {
  name: string;
  on: boolean;
  disabled?: boolean;
  onChange?: (on: boolean) => void;
}) {
  const [value, setValue] = useState(on);
  const [saving, setSaving] = useState(false);

  useEffect(() => setValue(on), [on]);

  async function flip() {
    const next = !value;
    setValue(next);
    setSaving(true);
    try {
      await setToolEnabled(name, next);
      onChange?.(next);
    } catch {
      setValue(!next);
    } finally {
      setSaving(false);
    }
  }

  return (
    <button
      type="button"
      role="switch"
      className="console-switch"
      aria-checked={value}
      aria-label={`${name} ${value ? "on" : "off"}`}
      disabled={disabled || saving}
      onClick={(e) => {
        e.stopPropagation();
        void flip();
      }}
    >
      <span className="console-switch-knob" />
    </button>
  );
}
