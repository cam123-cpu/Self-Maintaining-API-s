import { type FormEvent, useState } from "react";
import { api } from "../../api/client.ts";
import { useAction } from "../../api/use-action.ts";
import { Button, ErrorNotice, Field } from "../../ui/index.ts";

const EMPTY = { provider: "", from_version: "", to_version: "" };

export function DetectForm({ onStarted }: { readonly onStarted: () => void }) {
  const [values, setValues] = useState(EMPTY);
  const detect = useAction(api.detect);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const request = {
      provider: values.provider.trim(),
      from_version: values.from_version.trim(),
      to_version: values.to_version.trim(),
    };
    if (await detect.run(request)) {
      setValues(EMPTY);
      onStarted();
    }
  }

  const input = (name: keyof typeof EMPTY, pattern?: string) => (
    <input
      required
      pattern={pattern}
      maxLength={pattern ? 100 : 300}
      autoComplete="off"
      autoCapitalize="none"
      spellCheck={false}
      value={values[name]}
      onChange={(event) => setValues({ ...values, [name]: event.target.value })}
    />
  );

  return (
    <>
      <form className="field-row" onSubmit={(event) => void submit(event)}>
        <Field label="Provider, such as acmepay">{input("provider", "\\s*[a-z0-9][a-z0-9._\\-]*\\s*")}</Field>
        <Field label="From version">{input("from_version")}</Field>
        <Field label="To version">{input("to_version")}</Field>
        <Button type="submit" busy={detect.pending}>
          Compare
        </Button>
      </form>
      {detect.error && <ErrorNotice title="The comparison did not start" error={detect.error} />}
    </>
  );
}
