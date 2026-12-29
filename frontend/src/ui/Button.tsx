import type { ButtonHTMLAttributes } from "react";
import "./Button.css";

interface Props extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "className" | "style"> {
  /** At most one `primary` in view. `danger` stops or refuses something. */
  readonly variant?: "primary" | "secondary" | "danger";
  /** Work in progress: the button stays focusable, says so, and ignores clicks. */
  readonly busy?: boolean;
}

export function Button({ variant = "secondary", busy = false, type = "button", onClick, ...rest }: Props) {
  return (
    <button
      {...rest}
      type={type}
      className={`button button-${variant}`}
      aria-disabled={busy || undefined}
      aria-busy={busy || undefined}
      onClick={(event) => {
        if (busy) event.preventDefault();
        else onClick?.(event);
      }}
    />
  );
}
