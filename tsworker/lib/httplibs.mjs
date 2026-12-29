// Which access paths send an HTTP request.
const METHODS = ["get", "post", "put", "patch", "delete", "head", "options"];
const FETCH = ["global:fetch", "global:window.fetch", "global:globalThis.fetch", "node-fetch:default", "undici:fetch", "cross-fetch:default", "cross-fetch:fetch"];
const AXIOS = ["axios:default", "axios:axios", "axios:default.create()", "axios:axios.create()", "axios:AxiosInstance()", "axios:AxiosStatic()", "axios:Axios()"];
const WITH_BODY = new Set(["post", "put", "patch"]);

const table = new Map(FETCH.map((path) => [path, { isAxios: false }]));
for (const owner of AXIOS) {
  // `axios(config)`, `axios(url, config)` and `axios.request(config)`.
  table.set(owner, { isAxios: true, method: null, urlFirst: false });
  table.set(`${owner}.request`, { isAxios: true, method: null, urlFirst: false });
  for (const name of METHODS) {
    table.set(`${owner}.${name}`, { isAxios: true, method: name.toUpperCase(), urlFirst: true, hasBody: WITH_BODY.has(name) });
  }
}

export const requestKind = (path) => table.get(path);
export const isAxiosClient = (path) => AXIOS.includes(path);
