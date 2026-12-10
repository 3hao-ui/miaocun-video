FROM node:22-alpine AS builder

WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ .
ARG VITE_SITE_URL=http://localhost:5173
ARG VITE_BAIDU_VERIFICATION=codeva-REPLACE_ME
ENV VITE_SITE_URL=$VITE_SITE_URL \
    VITE_BAIDU_VERIFICATION=$VITE_BAIDU_VERIFICATION

RUN npm run build

FROM nginx:1.27-alpine

COPY --from=builder /app/dist /usr/share/nginx/html
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80
