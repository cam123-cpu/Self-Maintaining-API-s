import type { ReactNode } from "react";
import { visibleText } from "./format.ts";
import "./external.css";

interface TextProps {
  readonly text: string;
  /** Keep line breaks, for a longer passage such as a provider's quote. */
  readonly block?: boolean;
}

/** Text from a provider, a customer or a model. Always plain text, isolated, with hidden characters shown. */
export function ExternalText({ text, block = false }: TextProps) {
  if (block) {
    return (
      <div className="external external-block" dir="auto">
        {visibleText(text)}
      </div>
    );
  }
  return <bdi className="external">{visibleText(text)}</bdi>;
}

interface LinkProps {
  /** From outside, so it is checked. Anything but https is shown as text and cannot be opened. */
  readonly url: string;
  /** Our own words for the link. The host always follows them, so the reader sees where it goes. */
  readonly children: ReactNode;
}

function httpsHost(url: string): string | null {
  try {
    const parsed = new URL(url);
    const safe = parsed.protocol === "https:" && parsed.username === "" && parsed.password === "";
    return safe ? parsed.host : null;
  } catch {
    return null;
  }
}

/** The only way to link outside the app. Opens a new tab and sends no referrer. */
export function ExternalLink({ url, children }: LinkProps) {
  const host = httpsHost(url);
  if (host === null) {
    return (
      <span>
        {children} (link not opened: <ExternalText text={url} />)
      </span>
    );
  }
  return (
    <span>
      <a href={url} target="_blank" rel="noopener noreferrer">
        {children}
        <span className="visually-hidden"> (opens a new tab)</span>
      </a>{" "}
      <span className="external-host">{host}</span>
    </span>
  );
}

interface CodeProps {
  readonly code: string;
  /** Says what the code is, such as "Before". Read by screen readers. */
  readonly label: string;
}

/** Several lines of code or plain text in a fixed-width font. */
export function CodeBlock({ code, label }: CodeProps) {
  return (
    <pre className="code-block" role="region" aria-label={label} tabIndex={0}>
      <code>{visibleText(code)}</code>
    </pre>
  );
}
