from fastapi import APIRouter

from app.api.routes import (
    agents,
    ai,
    ai_checkpoints,
    app_integrations,
    apps,
    attachments,
    audit,
    dashboards,
    data_grids,
    designer,
    document_templates,
    export_import,
    fields,
    forms,
    ike_proxy,
    invitations,
    knowledge_bases,
    lookups,
    map_tiles,
    mcp_servers,
    members,
    meta,
    notifications,
    org_integrations,
    orgs,
    page_diagnostics,
    peer,
    promotions,
    shares,
    publishing,
    record_comments,
    records,
    reports,
    roles,
    rules,
    runtimes,
    saved_views,
    sections,
    shards,
    tables,
    tools,
    users,
    validation_rules,
    views,
    workflow_approvals,
    workflow_secrets,
    workflows,
)

api_router = APIRouter()
api_router.include_router(meta.router)
api_router.include_router(peer.router)
api_router.include_router(promotions.router)
api_router.include_router(shares.router)

# Auth & user routes
api_router.include_router(users.router)

# Org routes
api_router.include_router(orgs.router)

# Data-plane admin (shards, read replicas, org placement) — super admin only
api_router.include_router(shards.router)

# App routes
api_router.include_router(apps.router)

# Publishing / versioning routes
api_router.include_router(publishing.router)

# Export / import routes
api_router.include_router(export_import.router)

# Table routes
api_router.include_router(tables.router)

# Record routes (data plane)
api_router.include_router(records.router)

# Shared table routes

# Field routes
api_router.include_router(fields.router)

# Form routes
api_router.include_router(forms.router)

# Report routes
api_router.include_router(reports.router)

# Dashboard routes
api_router.include_router(dashboards.router)
api_router.include_router(sections.router)
# Runtime errors reported back by AI-built pages, fed into the next refine.
api_router.include_router(page_diagnostics.router)

# Workflow routes
api_router.include_router(workflows.router)

# Role routes
api_router.include_router(roles.router)

# Member routes
api_router.include_router(members.router)

# Invitation routes
api_router.include_router(invitations.router)

# Audit routes
api_router.include_router(audit.router)

# View routes
api_router.include_router(views.router)

# Saved views routes
api_router.include_router(saved_views.router)

# Record comment routes
api_router.include_router(record_comments.router)

# Designer routes
api_router.include_router(designer.router)

# Notification routes
api_router.include_router(notifications.router)

# Workflow approval routes
api_router.include_router(workflow_approvals.router)

# Workflow secrets routes
api_router.include_router(workflow_secrets.router)

# App integration routes (per-app SendGrid / Anthropic keys)
api_router.include_router(app_integrations.router)

# Org integration routes (per-org SendGrid for org-level invitations)
api_router.include_router(org_integrations.router)

# Lookup routes
api_router.include_router(lookups.router)

# Validation rule routes
api_router.include_router(validation_rules.router)

# Runtime routes
api_router.include_router(runtimes.router)

# AI routes
api_router.include_router(ai.router)

# Tool routes
api_router.include_router(tools.router)

# Agent routes
api_router.include_router(agents.router)

# Rule engine routes (shared validation across forms, grids, workflows)
api_router.include_router(rules.router)

# DataGrid routes (configurable record views, embeddable on Pages)
api_router.include_router(data_grids.router)

api_router.include_router(knowledge_bases.router)

api_router.include_router(document_templates.router)

api_router.include_router(mcp_servers.router)

# Attachment routes (blob-backed file/SVG storage)
api_router.include_router(attachments.router)

# AI checkpoint routes (per-user, per-resource code snapshots)
api_router.include_router(ai_checkpoints.router)

# ikeGPS proxy routes (used by PoleMeasure section via Pike.fetch)
api_router.include_router(ike_proxy.router)

# Basemap tile proxy + per-app provider config (keeps the tile key server-side)
api_router.include_router(map_tiles.router)
