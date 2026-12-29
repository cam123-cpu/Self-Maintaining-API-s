import type { ReactNode } from "react";
import "./Field.css";

interface Props {
  readonly label: string;
  /** One `input` or `select`. */
  readonly children: ReactNode;
}

/** A form control with its label above it. Put several in a `form` with the class `field-row`. */
export function Field({ label, children }: Props) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
    </label>
  );
}
