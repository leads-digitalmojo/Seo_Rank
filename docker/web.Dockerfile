# Next.js web image (standalone server).
# Build from the repo root:
#   docker build -f docker/web.Dockerfile \
#     --build-arg NEXT_PUBLIC_API_BASE_URL=https://<domain>/api \
#     --build-arg NEXT_PUBLIC_SUPABASE_URL=... --build-arg NEXT_PUBLIC_SUPABASE_ANON_KEY=... .
# NEXT_PUBLIC_* values are written into the JavaScript at build time: changing them
# needs a rebuild. They are public values (the browser sees them anyway).

FROM node:24-slim AS build
ENV NEXT_TELEMETRY_DISABLED=1 COREPACK_ENABLE_DOWNLOAD_PROMPT=0
RUN corepack enable
WORKDIR /web
COPY apps/web/package.json apps/web/pnpm-lock.yaml apps/web/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY apps/web ./
# public/ may be empty, and git does not keep empty folders.
RUN mkdir -p public
ARG NEXT_PUBLIC_API_BASE_URL
ARG NEXT_PUBLIC_SUPABASE_URL
ARG NEXT_PUBLIC_SUPABASE_ANON_KEY
RUN test -n "$NEXT_PUBLIC_API_BASE_URL" -a -n "$NEXT_PUBLIC_SUPABASE_URL" \
      -a -n "$NEXT_PUBLIC_SUPABASE_ANON_KEY" \
    || (echo "NEXT_PUBLIC_API_BASE_URL, NEXT_PUBLIC_SUPABASE_URL and NEXT_PUBLIC_SUPABASE_ANON_KEY are required" && exit 1)
RUN pnpm build


FROM node:24-slim
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
WORKDIR /web
COPY --from=build /web/.next/standalone ./
COPY --from=build /web/.next/static ./.next/static
COPY --from=build /web/public ./public
USER node
EXPOSE 3000
CMD ["node", "server.js"]
