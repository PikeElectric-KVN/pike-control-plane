# Shared tables between organizations

One organization owns master data, such as Employees fed from an HR system, and the integration that
fills it. Other organizations in the same install use it through a **read-only copy that is kept in
sync**, instead of each building the same integration.

- **The sharing org (the provider) decides what leaves:** which columns, which rows, and which
  organizations.
- **Inside the receiving org (the subscriber),** the copy is an ordinary table to its apps, so that
  org's own app roles still apply on top.

If the code and this document disagree, the code is the bug. Implementation:
- [`share_service.py`](../backend/app/services/share_service.py): offers, requests, decisions, copies.
- [`share_sync_service.py`](../backend/app/services/share_sync_service.py): keeping copies in step.
- [`share_provisioning.py`](../backend/app/services/share_provisioning.py): the database triggers.
- [`share_guard.py`](../backend/app/services/share_guard.py): the refusals.
- [`routes/shares.py`](../backend/app/api/routes/shares.py): the API.

---

## 1. Using it

Everything is under **Org → Shared data**, for org owners and admins (and super admins).

**In the providing org** (e.g. Corporate), on the *Shared by us* tab:

1. **Share a table.** Pick the table, untick sensitive columns (salary, SSN…), and optionally choose
   which rows go out (e.g. *division is Electric*).
   - Record ids and the created/updated dates always travel.
   - *Listed* makes the offer visible to every organization in this install.
2. **Review each request.** Approving it creates the copy straight away. You can narrow the rows for
   that one organization when approving. Rejecting needs a note, which the requester sees.
3. **Revoke** one organization, or **Retire** the share for everyone.

**In the receiving org** (e.g. Electric), on the *From other orgs* tab:

1. **Request** a listed share, with an optional note.
2. Once it's approved, the copy appears under Tables with a badge: *Shared from Corporate · read-only
   · synced 2m ago*.
3. Apps use it like any table: link fields, lookups and fills from it, reports, SQL views, row
   security.
4. **Resync** forces a full refresh. **Unsubscribe** ends the subscription; so does deleting the copy.

## 2. What's guaranteed

**What leaves the provider.** Only the approved columns, and only rows matching that subscriber's
row filter.
- A row edited out of the filter disappears from the copy at the next sync.
- Row filters are checked strictly: every condition must name a real column and compile.
  Conditions that follow links (`in_related`) or use the current user (`{{current_user}}`) are refused,
  because they mean nothing in another org.

**The copy is read-only for everyone, admins included.** A database trigger on the copy refuses every
`INSERT`, `UPDATE`, `DELETE` and `TRUNCATE` unless the transaction was opened by the sync engine. That
covers every path: forms, grids, the API, imports, workflows, AI-chat SQL and psql. The app also
refuses first, with a clear message (`SHARED_TABLE_READ_ONLY`):
- record writes;
- adding, editing or deleting fields;
- renaming the table;
- the builder adding a link column to it.

Relationships **to** the copy are allowed, since that's the main use ("this timesheet's employee").

**Roles in the receiving org apply on top.** It's a normal table to that org's apps:
- view permissions;
- hidden and read-only fields per role;
- row security (e.g. `manager_email = {{current_user_email}}` so managers see their team).

They can only narrow what the provider sent, never widen it.

**The provider can't break subscribers by accident.** A column a share sends out can't be deleted,
renamed or retyped until it's taken out of every share (`FIELD_SHARED`).

**When a share ends, the copy's rows are purged.** That applies to revoke, retire and unsubscribe.
The empty table stays, marked *share ended*, so apps that use it keep loading.

**Changing a share:**
- A column added to a share is added to every copy and filled by a full resync.
- A column removed from a share is dropped from every copy, and the subscriber's admins are notified.

## 3. How sync works

- **Change capture.** The first active subscription installs a trigger on the provider's table. It
  logs every insert, update, delete and truncate to the provider org's `_pike_share_changes` table,
  whichever code path made the change.
  - The log's sequence number orders changes reliably; `updated_at` can't (it's transaction-start
    time, and imports copy it).
  - The log lives in the org's own schema, so it moves with the org between shards.
  - The trigger is removed when the table's last active subscription ends.
- **The sync loop** runs on every backend instance every 10 seconds. Subscriptions are claimed with a
  lease, so instances never sync the same one at once. For each subscription it:
  1. reads the log past its last position;
  2. re-reads just those rows from the provider through the column list and row filter;
  3. upserts the rows that still match, and deletes the rest;
  4. advances its position.

  Re-applying a batch is harmless.
- **A full resync** happens on approval, after a `TRUNCATE`, after a column change, when the log was
  pruned past a subscription, on **Resync**, and **nightly for every copy**. It copies everything
  matching and removes everything else, so a copy that drifted for any reason repairs itself.
- **Log pruning.** Entries every subscription has consumed are deleted. So is anything older than
  7 days; a subscription that hadn't consumed those entries gets a full resync.
- **Freshness** is seconds. A copy is not for data that must be read-your-writes across orgs.

A subscription whose sync keeps failing shows the error on the Shared data page and on the badge, and
records a `SHARE_SYNC_FAILED` audit event.

## 4. Interactions

- **Data model:** a copy is not part of the receiving org's data model. It's left out of the
  fingerprint, data-model export and promotion.
- **Imports:** an import that names a table matching a copy binds to the copy (so links resolve) but
  never changes its schema or rows (`shared_copy_kept` issue).
- **App bundles** bind to a copy by name like any table.
- **Promotion:** shares are per install. Promoting an app that uses a copy needs the target org to
  subscribe to the same share in the next environment (see [promotions.md](promotions.md)).
- **Revert** leaves copies alone.

## 5. Audit

`SHARE_PUBLISHED`, `SHARE_UPDATED`, `SHARE_RETIRED`, `SHARE_REQUESTED`, `SHARE_APPROVED`,
`SHARE_REJECTED`, `SHARE_REVOKED`, `SHARE_ENDED`, `SHARE_SYNC_FAILED`. Decisions are recorded in both
organizations.

Bell notifications go to:
- the provider's admins, on a request;
- the requester, on approve or reject;
- the subscriber's admins, on revoke or a column removal.

## 6. API

| | |
| --- | --- |
| `GET /orgs/{id}/shares`, `POST /orgs/{id}/shares` | Provider: list / share (`{table_id, name, description?, field_ids[], row_filter?, listed}`) |
| `GET /orgs/{id}/shares/tables` | Provider: own tables and their shareable columns |
| `PATCH /shares/{id}`, `DELETE /shares/{id}` | Provider: edit / retire |
| `POST /share-subscriptions/{id}/approve` (`{row_filter?}`) · `/reject` (`{note}`) · `/revoke` (`{note?}`) | Provider decisions |
| `GET /orgs/{id}/share-catalog` | Subscriber: listed shares from other orgs, with this org's subscription |
| `GET`/`POST /orgs/{id}/share-subscriptions` | Subscriber: list / request (`{share_id, note?}`) |
| `POST /share-subscriptions/{id}/resync`, `DELETE /share-subscriptions/{id}` | Resync / unsubscribe |

Table responses carry `share_subscription_id` and `replica`
(`{share_name, provider_org_name, status, last_synced_at, last_error}`) for a copy.

## 7. Not in v1

- Writing back from a receiving org (e.g. change requests approved by the provider).
- Different column sets per subscriber (row filters are already per subscriber).
- Sharing across environments.
- Sharing a lookup list or a view.
- Live, uncopied access for orgs on the same database.
