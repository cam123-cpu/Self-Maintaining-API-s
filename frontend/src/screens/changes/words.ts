import type { ChangeKind, ChangeSpec, ChangeView, IdentityMethod, ReleaseSummary, Surface } from "../../api/types.ts";
import { visibleText } from "../../ui/index.ts";

export const SURFACE_WORDS: Record<Surface, string> = {
  openapi: "HTTP API",
  python_sdk: "Python SDK",
  ts_sdk: "TypeScript SDK",
};

export const FIX_WORDS: Record<ChangeView["fixability"], string> = {
  codemod: "Automatic",
  model: "Needs AI",
  report: "By hand",
};

/** How we know which package and version a file is. None of these says who published it. */
export const IDENTITY_WORDS: Record<IdentityMethod, string> = {
  wheel_metadata: "Stated by the file, in METADATA",
  npm_package_json: "Stated by the file, in package.json",
  openapi_info: "Stated by the file, in info",
  catalog_hash: "SHA-256 matches our catalog",
};

export const KIND_WORDS: Record<ChangeKind, string> = {
  "operation.removed": "Operation removed",
  "operation.moved": "Operation moved",
  "request.field_removed": "Request field removed",
  "request.field_renamed": "Request field renamed",
  "request.field_required": "Request field now required",
  "request.type_changed": "Request type changed",
  "request.constraint_tightened": "Request rule tightened",
  "request.default_changed": "Request default changed",
  "response.field_removed": "Response field removed",
  "response.field_renamed_or_moved": "Response field renamed or moved",
  "response.type_changed": "Response type changed",
  "response.enum_added": "New response value",
  "response.status_or_media_changed": "Response status or format changed",
  "auth.changed": "Authentication changed",
  "server.changed": "Server or API version changed",
  "sdk.symbol_removed_or_renamed": "SDK name removed or renamed",
  "sdk.signature_changed": "SDK arguments changed",
  "sdk.type_changed": "SDK type changed",
  "lifecycle.deprecated": "Deprecated",
  "behavior.changed": "Behaviour changed",
  unknown: "Change of an unknown kind",
};

export type Versions = Pick<ReleaseSummary, "package" | "from_version" | "to_version">;

/** For a title. Elsewhere use ReleaseName, which wraps better. */
export function releaseName(release: Versions): string {
  return visibleText(`${release.package} ${release.from_version} to ${release.to_version}`);
}

/** The place in the API or SDK, or null when the change is about the whole of it. */
export function placeOf({ location }: ChangeSpec): string | null {
  if (location.symbol !== null) return location.symbol.name;
  if (location.path === null) return null;
  return location.method === null ? location.path : `${location.method} ${location.path}`;
}

/** The server refuses to approve anything else: there would be nothing safe to write. */
export function canApprove(change: ChangeSpec): boolean {
  return change.replacement !== null && change.basis !== "prose";
}

export function isWaiting(view: ChangeView): boolean {
  return canApprove(view.change) && view.approval === null;
}
