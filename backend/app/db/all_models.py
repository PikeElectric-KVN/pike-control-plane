# Import all models so Alembic autogenerate can detect them.
# Only import this module from alembic/env.py — never from app code.
from app.models.user import User  # noqa: F401
from app.models.shard import Shard  # noqa: F401
from app.models.org import Org, OrgMembership  # noqa: F401
from app.models.app import App  # noqa: F401
from app.models.app_version import AppVersion  # noqa: F401
from app.models.data_model_version import DataModelVersion  # noqa: F401
from app.models.table import Table  # noqa: F401
from app.models.field import Field  # noqa: F401
from app.models.relationship import TableRelationship  # noqa: F401
from app.models.form import Form, FormField  # noqa: F401
from app.models.report import Report, Dashboard, Section  # noqa: F401
from app.models.workflow import Workflow, WorkflowStep, WorkflowRun  # noqa: F401
from app.models.workflow_step_run import WorkflowStepRun  # noqa: F401
from app.models.role import Role, PermissionGrant, FieldPermission, RowSecurityFilter  # noqa: F401
from app.models.app_membership import AppMembership  # noqa: F401
from app.models.app_invite import AppInvite  # noqa: F401
from app.models.audit import AuditEvent  # noqa: F401
from app.models.view import View  # noqa: F401
from app.models.ai_build_log import AIBuildLog  # noqa: F401
from app.models.ai_chat_history import AIChatHistory  # noqa: F401
from app.models.notification import Notification  # noqa: F401
from app.models.workflow_approval import WorkflowApproval  # noqa: F401
from app.models.org_invite import OrgInvite  # noqa: F401
from app.models.workflow_secret import WorkflowSecret  # noqa: F401
from app.models.workflow_queue import WorkflowQueueItem  # noqa: F401
from app.models.table_validation_rule import TableValidationRule  # noqa: F401
from app.models.runtime import Runtime  # noqa: F401
from app.models.tool import Tool  # noqa: F401
from app.models.agent import Agent  # noqa: F401
from app.models.agent_tool import AgentTool  # noqa: F401
from app.models.tool_test_job import ToolTestJob  # noqa: F401
from app.models.agent_chat_message import AgentChatMessage  # noqa: F401
from app.models.rule import Rule, RuleBinding  # noqa: F401
from app.models.data_grid import DataGrid  # noqa: F401
from app.models.knowledge_base import KnowledgeBase  # noqa: F401
from app.models.kb_document import KbDocument  # noqa: F401
from app.models.kb_chunk import KbChunk  # noqa: F401
from app.models.agent_knowledge_base import AgentKnowledgeBase  # noqa: F401
from app.models.mcp_server import McpServer  # noqa: F401
from app.models.agent_mcp_server import AgentMcpServer  # noqa: F401
from app.models.attachment import Attachment  # noqa: F401
from app.models.ai_checkpoint import AICheckpoint  # noqa: F401
from app.models.html_app_import import HtmlAppImport  # noqa: F401
from app.models.chat_attachment import ChatAttachment  # noqa: F401
from app.models.record_tombstone import RecordTombstone  # noqa: F401
from app.models.record_comment import RecordComment  # noqa: F401
from app.models.blob_deletion import BlobDeletionJob  # noqa: F401
