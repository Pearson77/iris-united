FROM node:20-slim AS builder

WORKDIR /app
COPY package*.json ./
RUN npm ci

COPY . .
RUN npm run build

FROM nginx:1.27.5-alpine

COPY nginx.conf /etc/nginx/nginx.conf
COPY nginx.upstreams.dynamic.conf /etc/nginx/iris-upstreams.conf
COPY --from=builder /app/dist /usr/share/nginx/html

EXPOSE 7777
HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
    CMD wget -q -O /dev/null http://127.0.0.1:7777/ || exit 1
