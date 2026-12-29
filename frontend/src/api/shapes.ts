export interface AnyShape {
  readonly check: (value: unknown, at: string) => void;
  readonly fields?: Readonly<Record<string, AnyShape>>;
  readonly literals?: readonly string[];
  readonly nullable?: boolean;
}

/**
 * Run-time descriptions of types.ts, for tests only. `Shape<T>` is invariant in T, so the compiler refuses a
 * description that is wider or narrower than the hand-written type.
 */
export interface Shape<T> extends AnyShape {
  /** Never set: it only carries T. */
  readonly type?: (value: T) => T;
}

function fail(at: string, expected: string, value: unknown): never {
  throw new Error(`${at}: expected ${expected}, got ${JSON.stringify(value)}`);
}

function primitive<T>(name: "string" | "number" | "boolean"): Shape<T> {
  return {
    check: (value, at) => {
      if (typeof value !== name) fail(at, name, value);
    },
  };
}

export const text = primitive<string>("string");
export const number = primitive<number>("number");
export const flag = primitive<boolean>("boolean");

export function oneOf<const L extends readonly string[]>(...literals: L): Shape<L[number]> {
  return {
    literals,
    check: (value, at) => {
      if (typeof value !== "string" || !literals.includes(value)) fail(at, literals.join(" | "), value);
    },
  };
}

export function nullable<T>(shape: Shape<T>): Shape<T | null> {
  return {
    ...(shape.literals ? { literals: shape.literals } : {}),
    nullable: true,
    check: (value, at) => {
      if (value !== null) shape.check(value, at);
    },
  };
}

export function list<T>(shape: Shape<T>): Shape<readonly T[]> {
  return {
    check: (value, at) => {
      if (!Array.isArray(value)) fail(at, "a list", value);
      value.forEach((item, index) => shape.check(item, `${at}[${index}]`));
    },
  };
}

/** Exactly these keys: one more or one less is an error. */
export function object<T extends object>(fields: { readonly [K in keyof T]-?: Shape<T[K]> }): Shape<T> {
  const byName = fields as Readonly<Record<string, AnyShape>>;
  return {
    fields: byName,
    check: (value, at) => {
      if (typeof value !== "object" || value === null) fail(at, "an object", value);
      const expected = Object.keys(byName).sort().join(", ");
      const actual = Object.keys(value).sort().join(", ");
      if (expected !== actual) fail(at, `the keys ${expected}`, Object.keys(value).sort());
      for (const [key, shape] of Object.entries(byName)) {
        shape.check((value as Record<string, unknown>)[key], `${at}.${key}`);
      }
    },
  };
}

export function byType<T extends { readonly type: string }>(shapes: {
  readonly [K in T["type"]]: Shape<Extract<T, { readonly type: K }>>;
}): Shape<T> {
  const byName = shapes as Readonly<Record<string, AnyShape>>;
  return {
    check: (value, at) => {
      const type = (value as { type?: string } | null)?.type ?? "";
      const shape = byName[type];
      if (!shape) fail(at, `type ${Object.keys(byName).join(" | ")}`, value);
      shape.check(value, at);
    },
  };
}
