import express, { type Request, type Response } from "express";

const app = express();
const port = 3000;

app.get("/", (_req: Request, res: Response) => {
	res.send("Hello World");
});

app.listen(3000, () => {
	console.log(`Server is running on port ${port}`);
});
