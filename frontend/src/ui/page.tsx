import { type ReactNode, useId } from "react";
import { Link } from "react-router";
import "./page.css";

interface Parent {
  readonly name: string;
  readonly to: string;
}

interface PageProps {
  /** Also the browser tab title. */
  readonly title: string;
  /** The h1, when it needs more than plain text. It must say the same as `title`. */
  readonly heading?: ReactNode;
  /** The screens above this one, outermost first. Shown as links over the title. */
  readonly parents?: readonly Parent[];
  /** One or two sentences under the title, when the title is not enough. */
  readonly intro?: ReactNode;
  /** Buttons for the whole page. */
  readonly actions?: ReactNode;
  readonly children: ReactNode;
}

/** The frame of every screen: the only h1, the tab title and the space between sections. */
export function Page({ title, heading = title, parents = [], intro, actions, children }: PageProps) {
  return (
    <div className="page">
      <title>{`${title} - sma`}</title>
      <header className="page-header">
        {parents.length > 0 && (
          <nav className="page-parents" aria-label="Parent pages">
            <ol>
              {parents.map((parent) => (
                <li key={parent.to}>
                  <Link to={parent.to}>{parent.name}</Link>
                </li>
              ))}
            </ol>
          </nav>
        )}
        <h1>{heading}</h1>
        {actions && <div className="page-actions">{actions}</div>}
        {intro && <div className="page-intro">{intro}</div>}
      </header>
      {children}
    </div>
  );
}

interface SectionProps {
  readonly title: string;
  readonly intro?: ReactNode;
  readonly children: ReactNode;
}

export function Section({ title, intro, children }: SectionProps) {
  const id = useId();
  return (
    <section className="section" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {intro && <div className="section-intro">{intro}</div>}
      {children}
    </section>
  );
}

interface Fact {
  readonly name: string;
  readonly value: ReactNode;
}

/** Name and value pairs, for the few facts at the top of a screen. */
export function Facts({ items }: { readonly items: readonly Fact[] }) {
  return (
    <dl className="facts">
      {items.map((item) => (
        <div key={item.name}>
          <dt>{item.name}</dt>
          <dd>{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}
