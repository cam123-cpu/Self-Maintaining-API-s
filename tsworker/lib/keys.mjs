// The keys that a change is about, and how two paths of keys compare.
import { COMPUTED, ELEMENT, fitsKeys } from "./values.mjs";

const ORDER = ["exact", "probable", "possible"];
export const weaker = (first, second) => (ORDER.indexOf(first) >= ORDER.indexOf(second) ? first : second);

/** One of the two is, or may be, a part of the other. */
export const overlaps = (given, wanted) =>
  given.slice(0, wanted.length).every((key, index) => key === COMPUTED || fitsKeys([key], [wanted[index]]) || wanted[index] === ELEMENT);

/** `given` is an object that has `wanted` somewhere below it. */
export const holds = (given, wanted) => given.length < wanted.length && fitsKeys(given, wanted.slice(0, given.length));

const pointerKeys = (pointer) => (pointer ? pointer.replace(/^\//, "").split("/").map((part) => part.replaceAll("~1", "/").replaceAll("~0", "~")) : []);

export function responseKeys(change) {
  const { transform } = change;
  if (transform?.type === "move_response_field") return [...transform.container, ...transform.from_path];
  return pointerKeys(change.location.pointer);
}

export function requestKeys(change) {
  const { transform } = change;
  if (transform?.type === "rename_request_field") return [...transform.container, transform.old_name];
  return change.location.direction === "request" && change.location.pointer ? pointerKeys(change.location.pointer) : null;
}
