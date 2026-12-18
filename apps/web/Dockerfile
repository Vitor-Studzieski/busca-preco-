FROM node:22-alpine

WORKDIR /app

COPY package.json package-lock.json ./
COPY apps/web/package.json ./apps/web/package.json
COPY packages/api-client/package.json ./packages/api-client/package.json
RUN npm ci

COPY apps/web ./apps/web
COPY packages/api-client ./packages/api-client

ENV NODE_ENV=production \
    HOSTNAME=0.0.0.0 \
    PORT=3000

RUN npm run build --workspace @busca-preco/web

EXPOSE 3000
CMD ["npm", "run", "start", "--workspace", "@busca-preco/web"]
