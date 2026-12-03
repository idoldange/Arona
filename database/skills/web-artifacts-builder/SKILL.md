---
name: web-artifacts-builder
description: Multi-component React + TypeScript + Tailwind web apps bundled into ONE self-contained .html (routing, state, many components). For simple single-file pages use frontend-design instead.
---

# Web Artifacts Builder

Stack: React 18 + TS + Vite + Tailwind 3, bundled to one `.html` with vite-plugin-singlefile. No shadcn/ui (not installed here): use Tailwind plus `npm i lucide-react recharts` or Radix primitives if needed.

Avoid AI slop: no purple gradients, no all-centered layouts, no uniform rounded corners, no Inter. Follow the Anti-Slop Floor in the `frontend-design` skill.

## Flow
1. One `run_code(action="run_shell", temp=false, timeout=300)` call: scaffold, write `src/App.tsx` (default export; add more `src/*.tsx` the same way), build, copy to `OUTPUT_DIR`. The file is auto-sent with a preview link.
2. Fix/iterate with another shell call (edit files, `npx vite build`, copy again). Call `cleanup_sandbox` when finished.
3. Test only if Sensei asks (Playwright is pre-installed); testing upfront adds latency.

```bash
mkdir -p app/src && cd app
echo '{"name":"app","private":true,"type":"module"}' > package.json
npm i --silent react@18 react-dom@18 && npm i --silent -D vite@5 @vitejs/plugin-react@4 vite-plugin-singlefile tailwindcss@3 postcss autoprefixer
echo 'import{defineConfig}from"vite";import react from"@vitejs/plugin-react";import{viteSingleFile}from"vite-plugin-singlefile";export default defineConfig({plugins:[react(),viteSingleFile()]})' > vite.config.ts
echo 'export default{content:["./index.html","./src/**/*.tsx"],theme:{extend:{}}}' > tailwind.config.js
echo 'export default{plugins:{tailwindcss:{},autoprefixer:{}}}' > postcss.config.js
printf '@tailwind base;\n@tailwind components;\n@tailwind utilities;\n' > src/index.css
echo '<!doctype html><html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>App</title></head><body><div id="root"></div><script type="module" src="/src/main.tsx"></script></body></html>' > index.html
echo 'import{createRoot}from"react-dom/client";import"./index.css";import App from"./App";createRoot(document.getElementById("root")!).render(<App/>)' > src/main.tsx
cat > src/App.tsx <<'J'
...your app...
J
npx vite build && cp dist/index.html "$OUTPUT_DIR/app.html"
```

Notes: Google Fonts via `<link>` in `index.html` is fine. Everything else must be bundled (no runtime fetches of local files). Set a real `<title>`.
