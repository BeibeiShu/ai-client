# AI Client Web

Use Node.js 26 and npm 11. Run `npm ci` and then `npm run dev`.

The browser uses the frontend hostname and protocol with API port 8000 by default. Set `NEXT_PUBLIC_API_BASE_URL` to override it. FastAPI accepts HTTP and HTTPS origins by default. Set `CORS_ORIGINS` to a JSON array of explicit origins to restrict access.

Run `npm run gen:api` after backend schema changes. The script uses the virtual environment in `../api/.venv` and exports the schema without starting FastAPI.
