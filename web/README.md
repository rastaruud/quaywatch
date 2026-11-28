# Quaywatch web interface

React 18 + TypeScript (strict) + Vite + Tailwind CSS 3. Built by the Dockerfile (stage 1); the result in `web/dist` is served by the backend.

    npm install
    npm run dev          # http://localhost:5173, API + WebSocket go to QW_BACKEND (default http://localhost:8080)
    npm run typecheck    # tsc --noEmit
    npm run build        # -> dist/

Colours are CSS variables in `src/index.css` (light and dark); `QW_ACCENT` from docker-compose overrides the accent at runtime.
