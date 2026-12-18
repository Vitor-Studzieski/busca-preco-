import { defineRailway, postgres, project, service, volume } from "railway/iac";

export default defineRailway(() => {
  const database = postgres("postgres");
  const apiFeeds = volume("api-feeds");
  const workerFeeds = volume("worker-feeds");

  const api = service("api", {
    volumeMounts: { "/feeds": apiFeeds },
    build: {
      builder: "DOCKERFILE",
      dockerfilePath: "apps/api/Dockerfile",
      watchPatterns: ["apps/api/**", "infra/**", "pyproject.toml", "uv.lock"],
    },
    preDeploy:
      "cd /app/apps/api && python manage.py migrate --noinput && python manage.py seed_markets && python manage.py import_product_list",
    healthcheck: "/api/v1/readyz/",
    replicas: 1,
    env: {
      DATABASE_URL: database.env.DATABASE_URL,
      DJANGO_DEBUG: "false",
      DJANGO_SECRET_KEY: { generator: "${{secret(64)}}", isSealed: true },
      DJANGO_ALLOWED_HOSTS: "api.railway.internal,${{web.RAILWAY_PUBLIC_DOMAIN}}",
      DJANGO_CSRF_TRUSTED_ORIGINS: "https://${{web.RAILWAY_PUBLIC_DOMAIN}}",
      PORT: "8000",
      RUN_MIGRATIONS: "false",
      TAUSTE_MODE: "feed",
      TAUSTE_FEED: "/feeds/tauste-marilia.json",
    },
  });

  const web = service("web", {
    build: {
      builder: "DOCKERFILE",
      dockerfilePath: "apps/web/Dockerfile",
      watchPatterns: ["apps/web/**", "packages/api-client/**", "package.json", "package-lock.json"],
    },
    replicas: 1,
    env: {
      API_INTERNAL_HOST: api.env.RAILWAY_PRIVATE_DOMAIN,
      PORT: "3000",
      NODE_ENV: "production",
    },
  });

  const worker = service("worker", {
    volumeMounts: { "/feeds": workerFeeds },
    build: {
      builder: "DOCKERFILE",
      dockerfilePath: "apps/api/Dockerfile",
      watchPatterns: ["apps/api/**", "infra/**", "pyproject.toml", "uv.lock"],
    },
    start: "python manage.py worker --concurrency 5",
    replicas: 1,
    env: {
      DATABASE_URL: database.env.DATABASE_URL,
      DJANGO_DEBUG: "false",
      DJANGO_SECRET_KEY: api.env.DJANGO_SECRET_KEY,
      DJANGO_ALLOWED_HOSTS: "api.railway.internal",
      PORT: "8000",
      RUN_MIGRATIONS: "false",
      TAUSTE_MODE: "feed",
      TAUSTE_FEED: "/feeds/tauste-marilia.json",
    },
  });

  const scheduler = service("daily-scheduler", {
    build: {
      builder: "DOCKERFILE",
      dockerfilePath: "apps/api/Dockerfile",
      watchPatterns: ["apps/api/**", "infra/**", "pyproject.toml", "uv.lock"],
    },
    start: "python manage.py daily_scheduler",
    replicas: 1,
    env: {
      DATABASE_URL: database.env.DATABASE_URL,
      DJANGO_DEBUG: "false",
      DJANGO_SECRET_KEY: api.env.DJANGO_SECRET_KEY,
      DJANGO_ALLOWED_HOSTS: "api.railway.internal",
      PORT: "8000",
      RUN_MIGRATIONS: "false",
    },
  });

  return project("busca-preco", {
    resources: [database, apiFeeds, workerFeeds, api, web, worker, scheduler],
  });
});
