// Stand-in for tests, not the real package. Express itself ships no types; the shape follows its documentation.
declare function express(): express.Application;

declare namespace express {
  interface Request {
    params: Record<string, string>;
    query: Record<string, string>;
    body: any;
    param(name: string, defaultValue?: any): any;
  }

  interface Response {
    json(body: unknown): Response;
    status(code: number): Response;
  }

  type Handler = (req: Request, res: Response) => void;

  interface Application {
    get(path: string, handler: Handler): Application;
    post(path: string, handler: Handler): Application;
    delete(path: string, handler: Handler): Application;
  }
}

export = express;
