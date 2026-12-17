"""FastAPI application (design doc §11.4).

The API is a thin shell over the RunService: it validates input, maps service
errors to status codes and serializes DTOs. It never decides policy, and the
browser never holds model backend credentials.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from ..config import Settings
from ..service import Conflict, InvalidArgument, NotFound, RunService, ServiceError, Unavailable
from ..service.task_queue import TaskQueue
from .dto import (
    ArtifactDTO, CandidateDTO, ContextProjectionDTO, CreateEvaluationDTO, CreateRunDTO,
    CreateRunResponseDTO, ErrorDTO, EventDTO,
    EventPageDTO, MessageDTO, ModelCallDTO, NoteDTO, RunListDTO, RunSnapshotDTO,
    RerunDTO, StatusDTO, SubmitMessageDTO, SubmitMessageResponseDTO, TaskDTO, TodoDTO,
    ToolCallDTO, ValidationDTO, WorkspaceDTO,
)
from .sse import normalize_event, stream_events
from .task_routes import build_task_router


def _candidate_dto(row: dict[str, Any]) -> CandidateDTO:
    return CandidateDTO(
        candidate_id=str(row.get("candidate_id", "")),
        candidate_hash=str(row.get("candidate_hash", "")),
        origin=str(row.get("origin", "")),
        format_verdict=str(row.get("format_verdict", "unknown")),
        independent_verdict=str(row.get("independent_verdict", "unavailable")),
        first_seen_attempt_id=row.get("first_seen_attempt_id"),
        first_seen_artifact_ref=row.get("first_seen_artifact_ref"),
        notes=str(row.get("notes", ""))[:300],
    )


#: A `types=` filter is an SQL IN-list; an unbounded list would exceed the
#: SQLite variable limit and turn a bad query string into a 500.
MAX_EVENT_TYPES = 50
#: A comparison is a table the operator reads; more rows than this is a mistake.
MAX_COMPARE_BATCHES = 20


def _all_events(service: RunService, run_id: str,
                types: list[str] | None = None) -> list[dict[str, Any]]:
    """Every event of a run, read page by page.

    `service.events` clamps a page to `pagination.max_page_size`, so a single
    call can only ever see the head of a long run.
    """
    out: list[dict[str, Any]] = []
    cursor = 0
    while True:
        page = service.events(run_id, after_seq=cursor, limit=None, types=types)
        items = page["items"]
        if not items:
            break
        out.extend(items)
        last = max(int(item.get("seq") or 0) for item in items)
        if last <= cursor:
            break  # the read does not move forward
        cursor = last
    return out


def _snapshot_dto(snap: dict[str, Any]) -> RunSnapshotDTO:
    return RunSnapshotDTO(
        run_id=snap["run_id"], task_id=snap.get("task_id"),
        task_title=snap.get("task_title", ""), challenge_id=snap.get("challenge_id", ""),
        status=snap["status"], verification_status=snap.get("verification_status", "NOT_CHECKED"),
        flag_status=snap.get("flag_status", "candidate"),
        final_answer=snap.get("final_answer"),
        candidates=[_candidate_dto(row) for row in (snap.get("candidates") or [])],
        reason=snap.get("reason"), stop_code=snap.get("stop_code"),
        model_id=snap.get("model_id", ""), usage=snap.get("usage") or {},
        todo_count=int(snap.get("todo_count", 0) or 0), revision=int(snap.get("revision", 0) or 0),
        last_seq=int(snap.get("last_seq", 0) or 0), created_at=str(snap.get("created_at", "")),
        ended_at=snap.get("ended_at"), execution_origin=snap.get("execution_origin", ""),
        interaction=snap.get("interaction", "autonomous"), active=bool(snap.get("active")),
        historical=snap.get("source") == "legacy",
        source=snap.get("source", "native"),
        ingest_method=snap.get("ingest_method", "native"),
        evaluation_scope=snap.get("evaluation_scope", "full"),
        judge_version=snap.get("judge_version"),
    )


_CONSOLE_ROUTERS: dict[str, Any] = {}


def _console_router(settings: Settings) -> Any:
    """The retriever the console searches with, built once per process.

    A new router per request would re-index the shared FTS file every time.
    """
    from ..retrieval.router import RetrievalRouter

    key = str(settings.project_root)
    router = _CONSOLE_ROUTERS.get(key)
    if router is None:
        router = RetrievalRouter(settings)
        _CONSOLE_ROUTERS[key] = router
    return router


def _live_run_state(store: Any, settings: Settings) -> dict[str, Any]:
    """The model and the budget of the most recent run - the real state."""
    try:
        rows = store.db.conn.execute(
            "SELECT run_id, model_id, created_at FROM runs ORDER BY created_at DESC LIMIT 1"
        ).fetchall()
    except Exception:  # noqa: BLE001 - an empty repository has no live run
        return {}
    if not rows:
        return {}
    run_id, model_id, created_at = rows[0]
    state: dict[str, Any] = {"run_id": run_id, "model_id": model_id or "",
                             "created_at": created_at or ""}
    try:
        run_dir = store.run_dir(run_id) if hasattr(store, "run_dir") else None
    except Exception:  # noqa: BLE001
        run_dir = None
    if run_dir is None:
        run_dir = settings.runs_root / str(run_id)
    if run_dir is not None:
        try:
            data = json.loads((Path(run_dir) / "state.json").read_text(encoding="utf-8"))
            budget = data.get("budget") or {}
            state.update({k: budget.get(k) for k in
                          ("tokens_limit", "tool_calls_limit", "wall_time_limit_seconds")})
        except (OSError, ValueError):
            pass
    return state


def _model_profiles(settings: Settings) -> list[dict[str, Any]]:
    """Every model profile with the state of its credential."""
    out: list[dict[str, Any]] = []
    for name, cfg in (settings.models.get("models") or {}).items():
        out.append({
            "name": name,
            "model_id": str(cfg.get("model_id") or name),
            "backend": str(cfg.get("backend") or "openai-compatible"),
            "base_url": str(cfg.get("base_url") or ""),
            "credentials": settings._credentials_state(cfg),
            "requires_key": bool(cfg.get("requires_key", True)),
            "context_window": int((cfg.get("context") or {}).get("max_model_len", 0) or 0),
            "thinking_default": bool(cfg.get("thinking_default", True)),
            "max_output_tokens": int((cfg.get("context") or {}).get("max_output_tokens", 0) or 0),
            "max_output_tokens_thinking": int(
                (cfg.get("context") or {}).get("max_output_tokens_thinking", 0) or 0),
        })
    return out


def _budget_profiles(settings: Settings) -> list[dict[str, Any]]:
    """Every budget profile with its limits."""
    out: list[dict[str, Any]] = []
    for name in (settings.policy.get("budget_profiles") or {}):
        try:
            profile = settings.budget_profile(name)
        except ValueError:
            continue
        out.append({
            "name": name,
            "max_tokens": int(profile.get("max_tokens", 0) or 0),
            "max_tool_calls": int(profile.get("max_tool_calls", 0) or 0),
            "max_steps": int(profile.get("max_steps", 0) or 0),
            "max_wall_time_s": int(profile.get("max_wall_time_s", 0) or 0),
        })
    return out


def _profile_name_for_model(settings: Settings, model_id: Any) -> str:
    """Which profile produced the model the last run used."""
    wanted = str(model_id or "")
    for name, cfg in (settings.models.get("models") or {}).items():
        if str(cfg.get("model_id") or "") == wanted:
            return name
    return ""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.load()
    service = RunService(settings)
    # The queue lives in this process: it starts one run after another.
    task_queue = TaskQueue(service, settings)

    app = FastAPI(title="CTF Harness Console", version="3.0", docs_url="/api/v1/docs")
    app.state.settings = settings
    app.state.service = service

    @app.exception_handler(ServiceError)
    async def _service_error(request: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=ErrorDTO(code=exc.code, message=exc.message,
                             request_id=request.headers.get("x-request-id")).model_dump(),
        )

    api = APIRouter(prefix="/api/v1")
    api.include_router(build_task_router(service, task_queue))

    # ---------- workspaces / tasks ----------
    @api.get("/workspaces", response_model=list[WorkspaceDTO])
    def workspaces() -> list[WorkspaceDTO]:
        store = service.store()
        items = store.workspaces()
        return [WorkspaceDTO(workspace_id=w["workspace_id"],
                             description=w.get("description", ""),
                             run_count=store.count_runs(workspace_id=w["workspace_id"]))
                for w in items]

    @api.get("/tasks", response_model=list[TaskDTO])
    def tasks(challenge_id: str | None = Query(None),
              workspace_id: str | None = Query(None),
              source_kind: str | None = Query(None)) -> list[TaskDTO]:
        return [TaskDTO(**{k: (v if v is not None else "") for k, v in t.items()
                           if k in TaskDTO.model_fields})
                for t in service.list_tasks(challenge_id, workspace_id, source_kind)]

    # ---------- runs ----------
    @api.get("/runs", response_model=RunListDTO)
    def list_runs(status: str | None = Query(None), challenge_id: str | None = Query(None),
                  task_id: str | None = Query(None), limit: int | None = Query(None),
                  offset: int = Query(0, ge=0)) -> RunListDTO:
        page = service.list_runs(status=status, challenge_id=challenge_id, task_id=task_id,
                                  limit=limit, offset=offset)
        items = []
        for row in page["items"]:
            snap = service.snapshot(row["run_id"])
            items.append(_snapshot_dto(snap))
        return RunListDTO(items=items, total=page["total"], limit=page["limit"], offset=page["offset"])

    @api.post("/runs", response_model=CreateRunResponseDTO, status_code=202)
    def create_run(payload: CreateRunDTO) -> CreateRunResponseDTO:
        snap, created = service.create_run(
            payload.task_id, model_profile=payload.model_profile,
            budget_profile=payload.budget_profile, thinking_override=payload.thinking_override,
            request_id=payload.request_id, parent_run_id=payload.parent_run_id,
            mock=payload.mock, allow_targets=payload.allow_targets,
            network_profile=payload.network_profile)
        return CreateRunResponseDTO(run_id=snap["run_id"], status=snap["status"], created=created,
                                    request_id=payload.request_id)

    @api.get("/runs/{run_id}", response_model=RunSnapshotDTO)
    def get_run(run_id: str) -> RunSnapshotDTO:
        return _snapshot_dto(service.snapshot(run_id))

    @api.get("/runs/{run_id}/events", response_model=EventPageDTO)
    def run_events(run_id: str, after_seq: int = Query(0, ge=0), limit: int | None = Query(None),
                   min_level: str | None = Query(None), types: str | None = Query(None)) -> EventPageDTO:
        type_list = [t.strip() for t in types.split(",") if t.strip()][:MAX_EVENT_TYPES] if types else None
        page = service.events(run_id, after_seq=after_seq, limit=limit, min_level=min_level,
                               types=type_list)
        return EventPageDTO(
            items=[EventDTO(**normalize_event(e)) for e in page["items"]],
            last_seq=page["last_seq"], limit=page["limit"], after_seq=page["after_seq"])

    @api.get("/runs/{run_id}/stream")
    async def run_stream(run_id: str, request: Request,
                         after_seq: int = Query(0, ge=0)) -> StreamingResponse:
        # The run must exist before the stream is opened.
        service.snapshot(run_id)
        last_event_id = request.headers.get("last-event-id")
        cursor = int(last_event_id) if last_event_id and last_event_id.isdigit() else after_seq
        store, _ = service._store_for(run_id)

        def fetch(after: int, limit: int) -> list[dict[str, Any]]:
            return store.events(run_id, after, limit)

        def terminal() -> bool:
            snap = service.snapshot(run_id)
            return not snap.get("active") and snap["status"] in _TERMINAL

        # A stream must not outlive the run by forever: a run left non-terminal by
        # a dead process would keep this connection open with no events. The
        # client resumes with Last-Event-ID, so a bounded stream loses nothing.
        max_seconds = float(settings.console_setting("sse", "max_stream_s", 3600))
        generator = stream_events(settings, fetch, cursor, terminal, max_seconds=max_seconds)
        return StreamingResponse(generator, media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @api.get("/runs/{run_id}/messages", response_model=list[MessageDTO])
    def run_messages(run_id: str) -> list[MessageDTO]:
        return [MessageDTO(message_id=m["message_id"], seq=int(m["seq"]), role=m["role"],
                            preview=m.get("content_preview", ""),
                            interaction=m.get("interaction", "autonomous"),
                            created_at=str(m.get("created_at", "")))
                for m in service.run_detail(run_id, "messages")]

    @api.get("/runs/{run_id}/notes", response_model=list[NoteDTO])
    def run_notes(run_id: str) -> list[NoteDTO]:
        import json

        rows = []
        for note in service.run_detail(run_id, "notes"):
            refs = note.get("refs") or "[]"
            rows.append(NoteDTO(entity_id=note["entity_id"], revision=int(note["revision"]),
                                text=note["text"],
                                refs=json.loads(refs) if isinstance(refs, str) else list(refs),
                                updated_at=str(note.get("updated_at", ""))))
        return rows

    @api.get("/runs/{run_id}/todos", response_model=list[TodoDTO])
    def run_todos(run_id: str) -> list[TodoDTO]:
        return [TodoDTO(entity_id=t["entity_id"], revision=int(t["revision"]), text=t["text"],
                        status=t.get("status", "pending"), updated_at=str(t.get("updated_at", "")))
                for t in service.run_detail(run_id, "todos")]

    @api.get("/runs/{run_id}/model-calls", response_model=list[ModelCallDTO])
    def run_model_calls(run_id: str) -> list[ModelCallDTO]:
        return [ModelCallDTO(**{k: v for k, v in call.items() if k in ModelCallDTO.model_fields})
                for call in service.run_detail(run_id, "model_calls")]

    @api.get("/runs/{run_id}/tool-calls", response_model=list[ToolCallDTO])
    def run_tool_calls(run_id: str) -> list[ToolCallDTO]:
        return [ToolCallDTO(**{k: v for k, v in call.items() if k in ToolCallDTO.model_fields})
                for call in service.run_detail(run_id, "tool_calls")]

    @api.get("/runs/{run_id}/artifacts", response_model=list[ArtifactDTO])
    def run_artifacts(run_id: str) -> list[ArtifactDTO]:
        return [ArtifactDTO(**{k: v for k, v in item.items() if k in ArtifactDTO.model_fields})
                for item in service.run_detail(run_id, "artifacts")]

    @api.get("/runs/{run_id}/artifacts/{artifact_id}/content")
    def run_artifact_content(run_id: str, artifact_id: str) -> dict[str, Any]:
        """The content of one artifact, read from the run's own store."""
        return service.artifact_content(run_id, artifact_id)

    @api.get("/runs/{run_id}/validations", response_model=list[ValidationDTO])
    def run_validations(run_id: str) -> list[ValidationDTO]:
        rows = []
        for item in service.run_detail(run_id, "validations"):
            # The stored column is `candidate_digest`; the API names it the
            # candidate hash so the client sees one name.
            rows.append(ValidationDTO(
                validation_id=str(item.get("validation_id", "")),
                kind=str(item.get("kind", "")),
                verdict=str(item.get("verdict", "")),
                candidate_hash=str(item.get("candidate_digest", "") or item.get("candidate_hash", "")),
                validator_ref=str(item.get("validator_ref", "")),
                validator_version=str(item.get("validator_version", "")),
                trace=item.get("trace"),
                created_at=str(item.get("created_at", ""))))
        return rows

    @api.get("/runs/{run_id}/context/{request_id}", response_model=ContextProjectionDTO)
    def run_context(run_id: str, request_id: str) -> ContextProjectionDTO:
        """The projection metadata of one model request, if it was recorded.

        The projection is built before the request is dispatched, so it carries
        no request id of its own. The request is located first (its turn and
        generation), and its projection is the last one recorded before the
        first attempt of that generation.
        """
        events = [normalize_event(e) for e in _all_events(service, run_id)]
        answered = next((e for e in events
                         if e["event_type"] == "model.responded"
                         and str((e.get("data") or {}).get("request_id") or "") == request_id), None)
        if answered is None:
            raise NotFound(f"no model call for request {request_id}")
        data = answered.get("data") or {}
        turn_id = str(data.get("turn_id") or "")
        generation = str(data.get("generation_id") or "")
        request_seq: int | None = None
        for event in events:
            if event["event_type"] != "model.requested":
                continue
            payload = event.get("data") or {}
            if str(payload.get("turn_id") or "") != turn_id:
                continue
            if generation and str(payload.get("generation_id") or "") != generation:
                continue
            request_seq = int(event.get("seq") or 0)
            break
        projection: dict[str, Any] | None = None
        for event in events:
            if event["event_type"] != "chain.projection":
                continue
            seq = int(event.get("seq") or 0)
            if request_seq is not None and seq >= request_seq:
                break
            payload = event.get("data") or {}
            if isinstance(payload.get("projection"), dict):
                projection = payload["projection"]
        if projection is None:
            raise NotFound(f"no context projection recorded for request {request_id}")
        return ContextProjectionDTO(
            request_id=request_id, input_budget=projection.get("input_budget"),
            estimated_tokens=projection.get("estimated_tokens"),
            usage_source=str(projection.get("usage_source") or "unknown"),
            messages=projection.get("messages"),
            compacted_groups=projection.get("compacted_groups"),
            overflow=bool(projection.get("overflow")))

    @api.get("/runs/{run_id}/report")
    def run_report(run_id: str) -> Any:
        path = service.report_path(run_id)
        if not path.is_file():
            raise NotFound(f"no report for run {run_id}")
        return FileResponse(path, media_type="text/markdown")

    @api.post("/runs/{run_id}/messages", response_model=SubmitMessageResponseDTO)
    def submit_message(run_id: str, payload: SubmitMessageDTO) -> SubmitMessageResponseDTO:
        result = service.submit_message(run_id, payload.text)
        return SubmitMessageResponseDTO(queued=bool(result.get("queued")),
                                        interaction=result.get("interaction", "assisted"))

    @api.post("/runs/{run_id}/cancel", response_model=RunSnapshotDTO)
    def cancel_run(run_id: str) -> RunSnapshotDTO:
        return _snapshot_dto(service.cancel(run_id))

    @api.post("/runs/{run_id}/rerun", response_model=CreateRunResponseDTO, status_code=202)
    def rerun(run_id: str, payload: RerunDTO) -> CreateRunResponseDTO:
        overrides = {k: v for k, v in payload.model_dump().items() if v is not None}
        snap, created = service.rerun(run_id, **overrides)
        return CreateRunResponseDTO(run_id=snap["run_id"], status=snap["status"], created=created,
                                    request_id=payload.request_id)

    # ---------- assets / evaluations / settings ----------
    @api.get("/skills")
    def skills() -> list[dict[str, Any]]:
        root = settings.skill_registry_root
        items = []
        if root.is_dir():
            for path in sorted(root.glob("*/SKILL.yaml")):
                import yaml

                manifest = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                items.append({"name": path.parent.name, "version": manifest.get("version", ""),
                              "description": manifest.get("description", ""),
                              "path": str(path.relative_to(settings.project_root))})
        return items

    @api.get("/skills/{name}")
    def skill_detail(name: str) -> dict[str, Any]:
        """The registered manifest and the body of one skill.

        The registered version is not the version a past run used; the run's
        frozen manifest carries that one.
        """
        import yaml

        root = settings.skill_registry_root
        manifest_path = root / name / "SKILL.yaml"
        if not manifest_path.is_file():
            raise NotFound(f"skill not found: {name}")
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
        body_path = root / name / "playbook.md"
        body = body_path.read_text(encoding="utf-8") if body_path.is_file() else ""
        return {
            "name": name,
            "version": str(manifest.get("version", "")),
            "description": str(manifest.get("description", "")),
            "status": str(manifest.get("status", "")),
            "matchers": manifest.get("matchers") or {},
            "body": body,
            "path": str(manifest_path.relative_to(settings.project_root)),
        }

    @api.get("/runs/{run_id}/skills")
    def run_skills(run_id: str) -> dict[str, Any]:
        """The skill versions one run actually used (from its frozen manifest)."""
        manifest = service.run_detail(run_id, "manifest") or {}
        return {"run_id": run_id, "skill_versions": manifest.get("skill_versions") or {}}

    @api.get("/knowledge")
    def knowledge(query: str | None = Query(None), top_k: int = Query(5, ge=1, le=20)) -> list[dict[str, Any]]:
        """Search the knowledge corpus.

        An empty query is not a search: the catalogue is served by
        `/knowledge/documents`, so an empty result here means "no hit", never
        "a directory listing with a score of zero".
        """
        from ..knowledge.manager import KnowledgeManager
        from ..retrieval.router import RetrievalRouter

        if not query or not query.strip():
            return []
        # The same retriever the agent's knowledge.lookup uses. Without it the
        # manager falls back to scoring every document by term presence, so the
        # console and the agent ranked the same query differently.
        manager = KnowledgeManager(settings, retrieval_router=_console_router(settings))
        return [{"source": s.source, "text": s.text, "score": s.score,
                 "title": s.title, "chunk_id": s.chunk_id, "document_id": s.document_id}
                for s in manager.lookup(query.strip(), top_k=top_k)]

    @api.get("/knowledge/documents")
    def knowledge_documents() -> list[dict[str, Any]]:
        """The document catalogue: what exists, with no relevance score."""
        from ..knowledge.manager import KnowledgeManager
        from ..retrieval.router import RetrievalRouter

        manager = KnowledgeManager(settings, retrieval_router=_console_router(settings))
        return [{"source": item["source"], "title": item["title"],
                 "heading": item.get("heading", ""),
                 "size_bytes": item["size_bytes"], "document_id": item["document_id"]}
                for item in manager.documents()]

    @api.get("/evaluations")
    def evaluations() -> list[dict[str, Any]]:
        from ..service.evaluation_service import EvaluationService

        return EvaluationService(service).batches()

    @api.get("/evaluations/compare")
    def evaluation_compare(batch_ids: str = Query(...)) -> dict[str, Any]:
        """Compare batches, with the constraints that make them comparable."""
        from ..service.evaluation_service import EvaluationService

        ids = [value.strip() for value in batch_ids.split(",") if value.strip()]
        if len(ids) > MAX_COMPARE_BATCHES:
            raise InvalidArgument(f"at most {MAX_COMPARE_BATCHES} batches can be compared")
        return EvaluationService(service).compare_batches(ids)

    @api.get("/evaluations/{batch_id}")
    def evaluation_detail(batch_id: str) -> dict[str, Any]:
        """The plan of one batch: every planned slot and what became of it.

        The plan is the source of truth: a planned attempt stays a slot even
        when it never started.
        """
        from ..service.evaluation_service import EvaluationService

        return EvaluationService(service).batch_detail(batch_id)

    @api.post("/evaluations", status_code=202)
    def create_evaluation(payload: CreateEvaluationDTO) -> dict[str, Any]:
        from ..service.evaluation_service import EvaluationService

        batch = EvaluationService(service).create_batch(
            dataset_version=payload.dataset_version, config=payload.config,
            task_ids=list(payload.task_ids), repeats=payload.repeats,
            model_profile=payload.model_profile, budget_profile=payload.budget_profile,
            thinking_override=payload.thinking_override)
        return batch.to_dict()

    @api.get("/config/overview")
    def config_overview() -> dict[str, Any]:
        """Every configuration field the console may change, with its value."""
        from .config_edit import overview as config_overview_

        return config_overview_(settings.project_root)

    @api.put("/config/value")
    def set_config_value(payload: dict[str, Any]) -> dict[str, Any]:
        """Change one configuration field.

        Only the fields the console knows are accepted, the value is checked
        against the field's type, and the file is rewritten with the comments
        intact - the previous content is kept under var/runtime/config_backup.
        """
        from .config_edit import ConfigEditError, patch as patch_config

        file = str(payload.get("file") or "")
        path = str(payload.get("path") or "")
        try:
            result = patch_config(settings.project_root, file, path, payload.get("value"))
        except ConfigEditError as exc:
            raise InvalidArgument(str(exc)) from None
        # The service must see the new configuration right away.
        settings.reload_config()
        return {"ok": True, **result}

    @api.put("/settings/defaults", response_model=StatusDTO)
    def set_settings_defaults(payload: dict[str, Any]) -> StatusDTO:
        """Choose the model and budget a new run uses when it names none.

        The choices are checked against the configuration: a profile that does
        not exist is refused instead of being stored and failing later.
        """
        model_profile = payload.get("model_profile")
        budget_profile = payload.get("budget_profile")
        known_models = set((settings.models.get("models") or {}).keys())
        known_budgets = set((settings.policy.get("budget_profiles") or {}).keys())
        if model_profile and str(model_profile) not in known_models:
            raise InvalidArgument(f"unknown model profile: {model_profile!r} "
                                  f"(known: {sorted(known_models)})")
        if budget_profile and str(budget_profile) not in known_budgets:
            raise InvalidArgument(f"unknown budget profile: {budget_profile!r} "
                                  f"(known: {sorted(known_budgets)})")
        settings.save_defaults(
            model_profile=str(model_profile) if model_profile else None,
            budget_profile=str(budget_profile) if budget_profile else None)
        return settings_status()

    @api.get("/settings/status", response_model=StatusDTO)
    def settings_status() -> StatusDTO:
        """What the service is actually using, and what it may be set to.

        The page used to report the *default* profile while the runs were on
        another model: the numbers were true of nothing. The model and the budget
        are now taken from the most recent run, the profiles are listed with
        their credential state, and the defaults a new run uses are settable.
        """
        store = service.store()
        effective = settings.build_effective_config()
        configured = effective.credentials == "configured"
        usage = store.usage_summary_all()
        slots = store.evaluation_slots_all()
        live = _live_run_state(store, settings)
        profile = settings.budget_profile(settings.default_budget_profile() or "default")
        token_limit = int(live.get("tokens_limit") or profile.get("max_tokens", 200000))
        tool_limit = int(live.get("tool_calls_limit") or profile.get("max_tool_calls", 60))
        max_steps = int(profile.get("max_steps", 60))
        wall_limit = int(live.get("wall_time_limit_seconds")
                         or profile.get("max_wall_time_s", 1800))
        return StatusDTO(
            model_configured=configured, backend=str(effective.backend),
            executor_backend=settings.executor_backend(), runtime_isolation="none",
            database=str(settings.runtime_db_path), test_database=str(settings.test_db_path),
            runs=store.count_runs(), tasks=len(service.list_tasks()),
            server_time=settings.project_root.name,
            config_state=effective.credentials,
            service_time=datetime.now().astimezone().isoformat(),
            model_id=str(live.get("model_id") or effective.model_id),
            thinking=bool(effective.thinking),
            token_limit=token_limit,
            tool_call_limit=tool_limit,
            max_steps=max_steps,
            wall_limit_s=wall_limit,
            model_requests=int(usage.get("requests", 0)),
            repair_requests=int(usage.get("repairs", 0)),
            retried_requests=int(usage.get("errors", 0)),
            unknown_usage_calls=int(usage.get("unknown", 0)),
            planned_slots=len(slots),
            failed_slots=sum(1 for slot in slots if slot.get("slot_status") == "failed"),
            # What is really in use, and what may be chosen.
            live_run_id=str(live.get("run_id") or ""),
            live_run_at=str(live.get("created_at") or ""),
            model_profiles=_model_profiles(settings),
            budget_profiles=_budget_profiles(settings),
            default_model_profile=settings.default_model_profile() or "",
            default_budget_profile=settings.default_budget_profile() or "",
            active_model_profile=_profile_name_for_model(settings, live.get("model_id")),
        )

    app.include_router(api)

    dist = settings.project_root / "web" / "dist"
    if dist.is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str) -> Any:
            # The path arrives percent-decoded, so `..%2f..%2fetc%2fpasswd`
            # reaches this handler as `../../etc/passwd`. Only a file that
            # really lives under web/dist may be served.
            root = dist.resolve()
            candidate = (root / full_path).resolve()
            inside = full_path and candidate.is_file() and (
                candidate == root or root in candidate.parents)
            if inside:
                return FileResponse(candidate)
            index = root / "index.html"
            if index.is_file():
                return FileResponse(index)
            raise NotFound(f"not found: {full_path}")

    return app


_TERMINAL = ("SUCCEEDED", "EXHAUSTED", "STOPPED", "FAILED", "CANCELLED",
             "INTERRUPTED")
