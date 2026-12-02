from __future__ import annotations
from typing import Optional
from sqlalchemy import select, func, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workflow import Workflow, WorkflowRun, WorkflowStep


class WorkflowRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, workflow_id: str) -> Optional[Workflow]:
        result = await self.db.execute(select(Workflow).where(Workflow.id == workflow_id))
        return result.scalar_one_or_none()

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[Workflow], int]:
        count_result = await self.db.execute(select(func.count()).select_from(Workflow))
        total = count_result.scalar_one()
        result = await self.db.execute(select(Workflow).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def list_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[Workflow], int]:
        count_result = await self.db.execute(
            select(func.count()).select_from(Workflow).where(Workflow.app_id == app_id)
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            select(Workflow).where(Workflow.app_id == app_id).offset(offset).limit(limit)
        )
        return result.scalars().all(), total

    async def create(self, **kwargs) -> Workflow:
        workflow = Workflow(**kwargs)
        self.db.add(workflow)
        await self.db.flush()
        await self.db.refresh(workflow)
        return workflow

    async def update(self, workflow: Workflow, **kwargs) -> Workflow:
        for key, value in kwargs.items():
            setattr(workflow, key, value)
        await self.db.flush()
        await self.db.refresh(workflow)
        return workflow

    async def delete(self, workflow: Workflow) -> None:
        await self.db.delete(workflow)
        await self.db.flush()


class WorkflowStepRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, step_id: str) -> Optional[WorkflowStep]:
        result = await self.db.execute(select(WorkflowStep).where(WorkflowStep.id == step_id))
        return result.scalar_one_or_none()

    async def list_by_workflow(self, workflow_id: str) -> list[WorkflowStep]:
        result = await self.db.execute(
            select(WorkflowStep).where(WorkflowStep.workflow_id == workflow_id)
        )
        return result.scalars().all()

    async def delete_all_for_workflow(self, workflow_id: str) -> None:
        await self.db.execute(delete(WorkflowStep).where(WorkflowStep.workflow_id == workflow_id))

    async def create(self, **kwargs) -> WorkflowStep:
        step = WorkflowStep(**kwargs)
        self.db.add(step)
        await self.db.flush()
        await self.db.refresh(step)
        return step

    async def delete(self, step: WorkflowStep) -> None:
        await self.db.delete(step)
        await self.db.flush()


class WorkflowRunRepository:
    """Reads and writes `workflow_runs`, which is on the org's shard (d002).

    `self.db` stays the CONTROL session — it is what callers hold, and it is
    where the workflow and trigger names below come from. Every `WorkflowRun`
    statement goes through `_data`, which resolves the shard from a
    control-plane parent and memoizes the session on `self.db`.

    Both listings used to be one join against `workflows` / `workflow_triggers`.
    Those stayed in the control database, so each is now a query per plane and a
    stitch in Python — two of the three cross-plane joins the plan names.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def _data_for_app(self, app_id: str) -> AsyncSession:
        from app.db.routing import data_db_for_app

        return await data_db_for_app(self.db, app_id)

    async def _data_for_workflow(self, workflow_id: str) -> AsyncSession:
        from app.db.routing import data_db_for_workflow

        return await data_db_for_workflow(self.db, workflow_id)

    async def create(self, **kwargs) -> WorkflowRun:
        run = WorkflowRun(**kwargs)
        data = await self._data_for_workflow(run.workflow_id)
        data.add(run)
        await data.flush()
        await data.refresh(run)
        return run

    async def list_by_app(
        self, app_id: str, offset: int = 0, limit: int = 100
    ) -> list[tuple[WorkflowRun, str, str | None]]:
        """Return (run, workflow_name, trigger_name) tuples for all workflows in the app."""
        from app.models.workflow import Workflow as WorkflowModel, WorkflowTrigger

        # Control plane: the app's workflows. Restricting the shard query to
        # these ids preserves the inner join's filter — a run whose workflow is
        # gone was excluded before and is excluded now.
        names = dict((await self.db.execute(
            select(WorkflowModel.id, WorkflowModel.name).where(WorkflowModel.app_id == app_id)
        )).all())
        if not names:
            return []
        data = await self._data_for_app(app_id)
        runs = list((await data.execute(
            select(WorkflowRun)
            .where(WorkflowRun.workflow_id.in_(list(names)))
            .order_by(WorkflowRun.triggered_at.desc())
            .offset(offset)
            .limit(limit)
        )).scalars().all())
        # Control plane again, for the trigger names — an outer join before, so
        # a missing trigger still yields a row, with None.
        trigger_ids = {r.trigger_id for r in runs if r.trigger_id}
        trigger_names: dict[str, str] = {}
        if trigger_ids:
            trigger_names = dict((await self.db.execute(
                select(WorkflowTrigger.id, WorkflowTrigger.name)
                .where(WorkflowTrigger.id.in_(list(trigger_ids)))
            )).all())
        return [(r, names[r.workflow_id], trigger_names.get(r.trigger_id)) for r in runs]

    async def list_by_workflow(
        self, workflow_id: str, offset: int = 0, limit: int = 50
    ) -> tuple[list[WorkflowRun], int]:
        data = await self._data_for_workflow(workflow_id)
        count_result = await data.execute(
            select(func.count()).select_from(WorkflowRun).where(WorkflowRun.workflow_id == workflow_id)
        )
        total = count_result.scalar_one()
        result = await data.execute(
            select(WorkflowRun)
            .where(WorkflowRun.workflow_id == workflow_id)
            .order_by(WorkflowRun.triggered_at.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(result.scalars().all()), total
