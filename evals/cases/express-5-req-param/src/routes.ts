import express from "express";

const app = express();

app.get("/users/:id", (req, res) => {
  const id = req.param("id");
  res.json({ id });
});

app.post("/orders", (req: express.Request, res: express.Response) => {
  res.json({ order: req.param("order") });
});

app.get("/items/:id", (req, res) => {
  res.json({ id: req.params.id });
});

const template = { param: (name: string) => `:${name}` };

export const path = `/users/${template.param("id")}`;
export default app;
