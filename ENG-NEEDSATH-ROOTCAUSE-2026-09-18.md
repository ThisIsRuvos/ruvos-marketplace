# ENG needsAuth root cause — google-chat-mcp (2026-09-18)

## Symptom

Cursor Team Marketplace shows **needsAuth** for the Ruvos Google Chat MCP after Cloud Run deploys or container restarts, even when users had previously connected.

## Root cause

Without `REDIS_URL`, FastMCP falls back to **ephemeral container disk** for OAuth state (DCR client registrations, PKCE/state nonces, encrypted upstream token storage). Cloud Run containers are replaced on deploy and can restart at any time; local disk is not durable across instances or revisions.

This affects **all** Cloud Run production deployments — not only multi-instance setups. Even `max-instances=1` does not guarantee the same container survives a new revision.

## Fix

1. Provision **Memorystore for Redis** (or equivalent shared Redis) in the same VPC/network path as Cloud Run.
2. Set `REDIS_URL` on the Cloud Run service (env var or Secret Manager reference).
3. Keep `JWT_SIGNING_KEY` and `STORAGE_ENCRYPTION_KEY` **stable across deploys** — rotating them invalidates existing FastMCP JWTs and encrypted token blobs.

## Status

- Frans greenlit Memorystore for google-chat-mcp.
- Eng wiring `REDIS_URL` in ops.
- README updated to document Redis as required for Cloud Run production.
