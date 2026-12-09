# The agent line — the RENTED loop (DeepSeek Harness) behind Lore's driver
# contract. The image pins the harness at the tag dsh-v0.2.2-rc.5
# (= 9c2670d3, 2026-11-18 — the newest rc; alphas and master are never
# pinned). The pin moves ATOMICALLY with vendor/dsh and the browser bundle
# banners (dsh-pin-gate.py); the harness migrates its OWN session logs on
# open (format v0→v4), so logs written by older images keep loading.
FROM node:24-bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
      git ca-certificates python3 make g++ \
    && rm -rf /var/lib/apt/lists/*
RUN corepack enable

WORKDIR /dsh
ARG DSH_SHA=9c2670d3bce5275e0d1610272958121af87787bb
RUN git clone --filter=blob:none https://github.com/deepseek-ai/deepseek-harness.git . \
    && git checkout $DSH_SHA
RUN pnpm install --frozen-lockfile && pnpm run build

# The Lore plugin lives INSIDE the harness workspace so its imports resolve
# against the workspace packages (same shape as the spike's spike-plugin).
# The npm deps the plugin's own imports need (the MCP SDK for the personal
# servers seam + its test fixture) are symlinked from the dsh-mcp-client
# workspace package — the same pinned versions its transport uses; tsconfig
# paths cover every @deepseek-ai/* workspace import already.
COPY plugin /dsh/lore-driver
RUN mkdir -p /dsh/lore-driver/node_modules/@modelcontextprotocol \
    && ln -s /dsh/packages/mcp/mcp-client/node_modules/@modelcontextprotocol/client /dsh/lore-driver/node_modules/@modelcontextprotocol/client \
    && ln -s /dsh/packages/mcp/mcp-client/node_modules/@modelcontextprotocol/server /dsh/lore-driver/node_modules/@modelcontextprotocol/server \
    && ln -s /dsh/packages/mcp/mcp-client/node_modules/@modelcontextprotocol/node /dsh/lore-driver/node_modules/@modelcontextprotocol/node \
    && ln -s /dsh/packages/mcp/mcp-client/node_modules/zod /dsh/lore-driver/node_modules/zod
# The DSH_HOME composition: the lore profile (dsh-base only) + the home patch
# carrying the plugin insert, the llm-pi-ai `lore` LLM route (plugin-upserted
# catalog) and the zero-tool disables.
COPY home /app/home

# The headless assembler bundle the BROWSER runs (see SYSTEM: dsh-conversation).
# Built here because this image already builds the whole dsh workspace, so the
# bundle and the loop are the same sha by construction. It is COPIED BEFORE the
# plugin tests because the plugin imports the lore event registry from it
# (map.ts -> ../../lore-conversation/src/lore-events.ts); the bundle itself is
# extracted to the frontend by conversation/sync-bundle.sh.
COPY conversation /dsh/lore-conversation

# The plugin's type check against the dsh this image builds: a moved or removed
# API stops the build (the tests run through tsx, which checks no types).
RUN node --max-old-space-size=8192 node_modules/typescript/bin/tsc -p lore-driver

# Build-time plugin tests (pure mapping/projection). entries.test.ts gates the reload replay (the live
# frames and the replayed ones come off the same mapEvent); ws-events.test.ts gates the standing
# event channel (the /ws/events protocol: same frames, per-session subscribe, auth);
# approvals.test.ts gates the dsh approval bridge (the parked ask, grants,
# the 409/404 expiry split); skills.test.ts gates the lore-skills provider +
# the served-toolset filter;  images.test.ts gates the multimodal prompt blocks + the per-turn
# image-capability upsert; image-result.test.ts gates the image-result proxy arm;
# presentation-meta.test.ts gates the result-time presentation split (a response's
# `presentation` object leaves the model's text and rides tool/result.meta; every
# other string is byte-identical); caps.test.ts gates the model-capability resolution
# (the ONE source); web-search.test.ts gates the Lore search providers' wire
# mapping + call-time credential resolution; boot-env.test.ts gates the
# standalone boot (no backend fetch rides the entry); time-stamps.test.ts gates
# the turn's time ground as its own lore-time context message;
# preload.test.ts gates the per-name preload dedupe against the active surface;
# session-agents.test.ts gates the session's dsh agent against a REAL loop
# (the inbox queue, per-claim prep, idle dispose, the creation-time clear);
# mcp-servers.test.ts gates the personal MCP seam against a REAL loop + a
# real streamable-http MCP fixture (claim-time mount, first-request tools,
# per-agent isolation, the ask/scrub listeners, the stalled-server bound,
# the redirect Authorization drop).
RUN node --import tsx/esm --test lore-driver/test/map.test.ts lore-driver/test/entries.test.ts lore-driver/test/driver.test.ts lore-driver/test/ws-events.test.ts lore-driver/test/approvals.test.ts lore-driver/test/skills.test.ts lore-driver/test/images.test.ts lore-driver/test/image-result.test.ts lore-driver/test/presentation-meta.test.ts lore-driver/test/caps.test.ts lore-driver/test/web-search.test.ts lore-driver/test/boot-env.test.ts lore-driver/test/time-stamps.test.ts lore-driver/test/preload.test.ts lore-driver/test/session-agents.test.ts lore-driver/test/mcp-servers.test.ts lore-driver/test/tool-trace.test.ts

# The test feeds a real session log.
RUN node --import tsx/esm --test lore-conversation/test/conversation.test.ts lore-conversation/test/lore-nodes.test.ts
RUN cd /dsh/lore-conversation && pnpm exec tsdown --config tsdown.config.ts \
    && node test/bundle-smoke.mjs

ENV DSH_HOME=/app/home
ENV PORT=8090
EXPOSE 8090

# boot-env.ts fetches the web-search env from the backend, then runs the CLI
# in-process on the lore profile; the plugin's HTTP server keeps the process
# alive (no headless/web app bundle — nothing exits on its own).
CMD ["node", "--import", "tsx/esm", "lore-driver/src/boot-env.ts", "--profile", "lore"]
