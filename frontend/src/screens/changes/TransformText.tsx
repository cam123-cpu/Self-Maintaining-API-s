import type { NewArg, OldArg, RewriteArgs, SetVersionPin, Transform } from "../../api/types.ts";
import { CodeBlock, ExternalText } from "../../ui/index.ts";

const PIN_WORDS: Record<SetVersionPin["pin"], string> = {
  http_header: "request header",
  client_option: "client option",
  module_attribute: "module setting",
};

interface Props {
  readonly transform: Transform;
  readonly symbol: string | null;
}

/** The fix of a rule, in a sentence. */
export function TransformText({ transform, symbol }: Props) {
  switch (transform.type) {
    case "rename_symbol":
      return (
        <p>
          Rename {symbol === null ? "the old name" : <Name text={symbol} />} to <Name text={transform.new_name} />{" "}
          where it is used.
        </p>
      );
    case "rewrite_args":
      return <Arguments transform={transform} />;
    case "rename_request_field":
      return (
        <p>
          In the request, send <Name text={dotted(transform.container, transform.new_name)} /> instead of{" "}
          <Name text={dotted(transform.container, transform.old_name)} />.
          {transform.wrap === "list" && " The value is put in a list."}
        </p>
      );
    case "move_response_field":
      return (
        <p>
          Read <Name text={dotted(transform.container, ...transform.to_path)} /> from the response instead of{" "}
          <Name text={dotted(transform.container, ...transform.from_path)} />.
        </p>
      );
    case "set_version_pin":
      return (
        <p>
          Set the {PIN_WORDS[transform.pin]} <Name text={transform.name} /> to <Name text={transform.to_value} />{" "}
          where it is now <Name text={transform.from_values.join(" or ")} />.
        </p>
      );
  }
}

function Arguments({ transform }: { readonly transform: RewriteArgs }) {
  return (
    <>
      <p>Write the arguments of the call in the new form. The values stay as they are.</p>
      <div className="changes-compare">
        <div>
          <h3>Old arguments</h3>
          <CodeBlock code={`(${transform.old_args.map(oldArg).join(", ")})`} label="Old arguments" />
        </div>
        <div>
          <h3>New arguments</h3>
          <CodeBlock code={`(${transform.new_args.map(newArg).join(", ")})`} label="New arguments" />
        </div>
      </div>
      {transform.keep_keywords.length > 0 && (
        <p>
          Unchanged when present: <Name text={transform.keep_keywords.join(", ")} />.
        </p>
      )}
    </>
  );
}

function oldArg(arg: OldArg): string {
  const name = arg.position === null && arg.keyword !== null ? `${arg.keyword}=${arg.ref}` : arg.ref;
  return arg.required ? name : `[${name}]`;
}

function newArg(arg: NewArg): string {
  switch (arg.type) {
    case "pass":
      return arg.keyword === null ? arg.ref : `${arg.keyword}=${arg.ref}`;
    case "object":
      return `{ ${arg.entries.map((entry) => `${entry.key}: ${entry.ref}`).join(", ")} }`;
    case "undefined":
      return "undefined";
  }
}

const dotted = (container: readonly string[], ...path: readonly string[]) => [...container, ...path].join(".");

function Name({ text }: { readonly text: string }) {
  return (
    <code>
      <ExternalText text={text} />
    </code>
  );
}
