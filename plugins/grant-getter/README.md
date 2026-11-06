# Grant Getter

Cursor plugin for [Grant Getter](https://grantgetter.ai), Ruvos's grant discovery product.

## Before you connect

You need a Grant Getter account with access. Check that you can sign in at
grantgetter.ai first. An account without access is refused at sign-in with
`access_denied: this account does not have Grant Getter access`; ask the Grant
Getter admin for access.

## Connect

1. Install from the Ruvos Team Marketplace.
2. Click **Connect**. A Grant Getter page opens in your browser.
3. Sign in, choose **Read-only** (default) or **Read & write**, and click **Allow**.

To switch between Read-only and Read & write, disconnect under grantgetter.ai
Profile → API access → Connected apps, then connect again.

## Access levels

- **Read-only:** search grants, open grant details, see saved grants,
  recommendations and notifications.
- **Read & write:** also save or hide grants, share grants with your team,
  track applications and update keyword profiles. Changes appear under your name.

## MCP endpoint

`https://grantgetter.ai/api/mcp`

Setup for other clients: https://grantgetter.ai/connect

## Try it

- "Search Grant Getter for open broadband grants closing in the next 60 days."
- "What grants does Grant Getter recommend for me?"
- "Show me my saved grants in Grant Getter."
