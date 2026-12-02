# Promotions between environments

Moving an app, or an org's data model, from Dev → QA → UAT → Prod, with a request, an approval and
an audit trail. **Org admins request. The super admin of the target environment approves.**

Promotion reuses the export/import machinery ([export-import.md](export-import.md)). This document
covers the trust model, the one-time setup for each hop, what moves, and what the approver sees.

If the code and this document disagree, the code is the bug. Implementation:
[`peer_link_service.py`](../backend/app/services/peer_link_service.py),
[`promotion_request_service.py`](../backend/app/services/promotion_request_service.py) (source side),
[`peer_client.py`](../backend/app/services/peer_client.py) and
[`promotion_apply_service.py`](../backend/app/services/promotion_apply_service.py) (target side),
and [`routes/peer.py`](../backend/app/api/routes/peer.py) / [`routes/promotions.py`](../backend/app/api/routes/promotions.py).

---

## 1. Trust model

Each environment is a separate install, with its own database and `SECRET_KEY`. They connect one hop
at a time, and **the target pulls from the source**:

```
Dev  ◀──pulls── QA  ◀──pulls── UAT  ◀──pulls── Prod
```

- The source issues a **read-only peer key** (`pk_pl_…`) for one named target environment. It shows
  the key once and stores only its sha256.
- The target stores the key **Fernet-encrypted** and uses it to list requests addressed to it,
  download their frozen bundles, claim one, and report the outcome.
- **The key can do nothing else.** It cannot read other data or write anything except claims and
  outcomes on requests addressed to its environment.
- Every peer call also sends `X-Pike-Environment: <target's ENVIRONMENT_NAME>`. If that doesn't match
  the environment the key was issued for, the call gets 403. A key pasted into the wrong install is
  refused instead of serving another environment's requests.
- **A lower environment can never write to a higher one.** Dev never calls QA, and nothing reaches QA
  until QA's super admin approves it.
- Revoking or rotating a key at the source takes effect immediately; the target gets 401.

Network: the target's backend needs outbound HTTPS to the source's backend URL. Plain `http` and
redirects are refused (`PEER_ALLOW_INSECURE_URLS=true` is for local loopback only).

## 2. One-time setup per hop

Each install needs `ENVIRONMENT_NAME` set (`Dev`, `QA`, `UAT`, `Prod`). It drives the badge in the
top bar, and a target can't identify itself to its upstream without it. In Azure it comes from the
`environmentDisplayName` Bicep parameter.

Example for Dev → QA. Repeat for QA → UAT and UAT → Prod.

1. **Dev super admin:** Admin → Promotions → *Downstream keys* → enter `QA` → **Issue key**. Copy the
   key; it isn't shown again.
2. Hand the key to QA's super admin, as you would an API token.
3. **QA super admin:** Admin → Promotions → *Upstream* → **Set up**. Enter name `Dev`, Dev's
   **backend** URL (`https://…`) and the key → **Save** → **Test connection**. The test calls Dev's
   `GET /api/v1/peer/meta` and confirms Dev accepts this install as `QA`.

To rotate a key, use **Rotate** in Dev and paste the new key into QA's upstream with **Edit**.
Leaving the key blank on Edit keeps the stored one. To cut QA off, use **Revoke** in Dev.

## 3. Requesting (source environment, org owner/admin)

There are two kinds of request:

| | Where | What it carries |
| --- | --- | --- |
| **App** | Publishing → Promote → *Request promotion* | The app's latest published version, plus the org's data model it binds to |
| **Data model** | Tables → *Promote Data Model* | The org's published data model only. Works for an org with no apps |

Before a request is accepted:

| Refusal (409) | Fix |
| --- | --- |
| `APP_NOT_PUBLISHED` | Publish the app. The modal offers to do it |
| `APP_UNPUBLISHED_CHANGES` | The draft is ahead of the latest version. The modal offers **Publish vN+1 and request** |
| `APP_VERSION_NOT_LATEST` | Request the latest version |
| `PROMOTION_ALREADY_OPEN` | One open request per app (or org model) per target. Cancel it or wait |

**The data model version is handled for you.** If tables changed since the last data model version
(or it was never published), the request publishes the next version itself; the modal says so
beforehand. Nobody has to publish the data model as a separate step.

**Reference data.** The requester ticks the tables whose **rows** should travel: lists and master
data. In the target, those rows are inserted or updated by id and never deleted. Transactional data
never moves unless someone ticks it.

**Frozen at request time.** The app bundle and the model bundle (with the ticked rows) are built when
the request is made and stored at the source, capped at `PROMOTION_MAX_BUNDLE_MB` (default 100). The
approver reviews exactly what will land, even if Dev changes in the meantime. The bundles are deleted
once the request is decided.

The requester can cancel while the request is pending. The outcome arrives in their notification
bell, with the approver's note.

## 4. Approving (target environment, super admin)

The top bar shows *N to approve*. Admin → Promotions → **Inbox** lists the upstream's pending
requests, fetched live. **Review** shows:

- **Into organization.** Defaults, in order, to where this app's lineage landed before, then to the
  org with the same slug. Otherwise pick one.
- **App: create or update.** Apps are matched by **lineage** first (the same app across environments,
  even after a rename), then by name. The plan shows what the update replaces and keeps.
- **Data model action:**
  - `import`: this org is behind, so the tables converge (nothing is dropped) and the version is
    stamped.
  - `records_only`: already at this version, so only reference rows load.
  - `skip_ahead`: this org is ahead, so it's left alone and a warning is shown.
- **Workflows.** Lists which are kept (keeping id, on/off state, runtime, run history and pending
  approvals), which are new and arrive **off**, which are no longer in the app and get removed, and
  any ambiguous duplicate names.
- **Active on arrival.** Tools, agents and MCP servers run code or call out as soon as the promotion
  lands, so they're listed explicitly.
- **Blockers.** `APP_TARGET_AHEAD` means the app here is already at or past this version. Publish a
  higher version at the source and request again. Other blockers: the request isn't open, or no org
  is chosen.

**Approve and apply:**

1. Logs the decision as `applying`, so a second approver can't start the same request.
2. Claims the request upstream.
3. Downloads both bundles and checks each against the sha256 recorded at request time.
4. Applies them in one transaction: the data model first, then the app.
5. Reports the outcome back to the source.

If anything fails, **nothing is left behind**: no tables, no version stamps, no partial app. The log
and the source request are both marked `failed`, with the reason. Approving twice is a no-op.

**Reject** needs a note, and the requester sees it.

If the report back can't be delivered (a network blip after a successful apply), the decision here
still stands. The report is retried on the next inbox load, or with **Retry report** in History.

### Knowledge bases

- **What travels:** every knowledge base and its documents' text, **with their embeddings**.
  Document-generation templates also bring their `.docx` files.
- **Same embedding model in the target** (e.g. `text-embedding-3-small` in both environments): the
  vectors are reused as they are, so documents arrive **searchable**, with no re-embedding and no cost.
  It doesn't matter that the target uses a different Foundry resource, key or deployment name.
- **Otherwise** (a different model, or the bundle would exceed `PROMOTION_MAX_BUNDLE_MB` with vectors,
  so only text was sent): documents arrive **pending**. They're embedded automatically after the
  promotion lands, using the **target's own** AI settings: the app's "Azure OpenAI (embeddings)"
  integration, or the environment's `AZURE_OPENAI_*` settings. Any that fail are marked failed with
  the reason. **Reindex pending** on the knowledge base page retries them.
- **Documents that changed at the source** (same title, different text) are **updated** in place on
  the next promotion. A document the source no longer has is never deleted.
- The approval result shows how many documents were added, updated, and are being embedded.

### What doesn't travel

Members, integrations and their credentials (including the embeddings integration), workflow
secrets, and file attachments other than document templates. In create mode only the approver has
access at first. Add members and set up integrations in the app afterwards.

### Versions match across environments

A promotion lands at the **same version numbers** as the source: app v3 in Dev is app v3 in QA, and
data model v5 is stamped v5 (with the source's fingerprint).

To keep it that way, a super admin turns on **"New versions arrive only by promotion"** under
Admin → Promotions in QA, UAT and Prod. With it on:

- publishing an app, reverting to an earlier version, publishing a data model version, and importing
  app or data-model bundles by hand are refused (`PUBLISH_VIA_PROMOTION_ONLY`) — through the UI, the
  API and the AI builder alike;
- promotion itself still applies and stamps versions;
- builders can still edit and test drafts — they just can't turn them into a version there;
- the Publish and Revert buttons are hidden and the Publishing page says why.

It's stored in the database (`platform_settings`), so it changes without a redeploy; the setting
records who changed it last and when, and each change is logged. If someone published directly in a
higher environment before the switch was on, that environment is ahead and promotions of that app
are blocked until the source publishes a higher version.

## 5. Audit

- Source: `PROMOTION_REQUESTED`, `PROMOTION_CANCELLED`, `PROMOTION_CLAIMED`, `PROMOTION_APPROVED`,
  `PROMOTION_REJECTED`, `PROMOTION_FAILED`.
- Target: `PROMOTION_APPLIED`.
- Each target also keeps every decision in Admin → Promotions → History (`promotion_logs`).

## 6. API

Requester (source):

| | |
| --- | --- |
| `GET /promotion-targets` | This environment's name and its downstream targets |
| `GET /apps/{id}/promotions/preflight?target_env=` | Versions, model state, reference-table candidates with row counts, blockers |
| `POST /apps/{id}/promotions` | `{target_env, reference_table_ids[], note?, version_number?, publish_first?}` |
| `GET /orgs/{id}/data-model/promotions/preflight?target_env=` | The same, for a data-model request |
| `POST /orgs/{id}/data-model/promotions` | `{target_env, reference_table_ids[], note?}` |
| `GET /apps/{id}/promotions`, `GET /orgs/{id}/promotions?kind=` | History |
| `POST /promotions/{id}/cancel` | Pending requests only |

Super admin:

| | |
| --- | --- |
| `GET`/`POST /admin/peer-links`, `POST /admin/peer-links/{id}/rotate`, `DELETE /admin/peer-links/{id}` | Downstream keys. The key is returned only by create and rotate |
| `GET`/`PUT`/`DELETE /admin/promotions/upstream`, `POST /admin/promotions/upstream/test` | Upstream |
| `GET /admin/promotions/inbox`, `GET /admin/promotions/inbox/count` | Inbox (the count is cached for 60 s) |
| `POST /admin/promotions/requests/{rid}/plan`, `…/approve` (`{target_org_id?}`), `…/reject` (`{note}`) | Decide |
| `GET /admin/promotions/history`, `POST /admin/promotions/history/{id}/retry-report` | History |

Peer (`Authorization: Bearer pk_pl_…` + `X-Pike-Environment`):

| | |
| --- | --- |
| `GET /peer/meta` | Source identity and the key's target environment |
| `GET /peer/requests?status=` | Requests addressed to the caller (default `pending`) |
| `GET /peer/requests/{id}` | One request, with bundle checksums and manifests |
| `GET /peer/requests/{id}/bundles/{app\|model}` | A frozen bundle |
| `POST /peer/requests/{id}/claim` | `pending → in_progress`. Idempotent for the same key |
| `POST /peer/requests/{id}/outcome` | `{status: approved\|rejected\|failed, decided_by, note?, target_version?, result?}`. Idempotent |

## 7. Settings

| | Default | |
| --- | --- | --- |
| `ENVIRONMENT_NAME` | (empty) | This install's name. Required to pull from an upstream |
| `PROMOTION_MAX_BUNDLE_MB` | 100 | Per-bundle cap, at request time and on download |
| `PEER_HTTP_TIMEOUT_SECONDS` | 120 | Per peer call |
| `PEER_ALLOW_INSECURE_URLS` | false | Allow `http://` upstreams (local loopback and tests only) |

### Shared tables

Shares between orgs ([shared-tables.md](shared-tables.md)) are per install. A copy of another org's
table is not part of the data model a promotion carries; an app that uses one binds to a same-named
table in the target, so the target org should subscribe to the same share in that environment first.

## 8. Limits (v1)

- One upstream per environment. Approve runs synchronously, and the size cap keeps it inside the
  ingress timeout.
- The target org must already exist. Orgs aren't created automatically.
- No rollback button. Promote a fixed version, or revert in the target.
- If someone published directly in a higher environment, that environment is ahead and the request
  is blocked until the source publishes a higher version.
