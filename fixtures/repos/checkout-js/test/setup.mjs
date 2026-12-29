// Resolve the SDK to our stand-in, so the tests need no installed package.
import { registerHooks } from "node:module";

const fake = new URL("./fakes/stripe.mjs", import.meta.url).href;

registerHooks({
  resolve(specifier, context, next) {
    return specifier === "stripe" ? { url: fake, shortCircuit: true } : next(specifier, context);
  },
});
