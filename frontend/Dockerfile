FROM node:20-alpine AS builder

WORKDIR /app

# Build-time variable — the backend API URL must be known at image build time
# because Vite bakes VITE_* vars into the static bundle.
ARG VITE_API_BASE_URL=http://localhost:8000/api/v1
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL

COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts

COPY . .
# Use vite build directly instead of `npm run build` (which runs `tsc -b && vite build`).
# tsc type-checking is skipped here — run it separately in CI with `npm run build`.
# Vite uses esbuild internally and does not require tsc to produce a working bundle.
RUN npx vite build

# ---- Runtime stage: nginx serves the static bundle ----
FROM nginx:1.27-alpine

COPY --from=builder /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
