"""CLI entry point (design doc §10.1)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated, Optional

import typer

from .adapters.local_dir import ChallengeValidationError, LocalChallengeAdapter
from .adapters.task_catalog import TaskCatalogAdapter
from .config import Settings
from .net_scope import subnet_of
from .service import RunService
from .verify.flag_validator import FlagValidatorError

app = typer.Typer(name="ctf-harness", help="Automated CTF solving harness", no_args_is_help=True)
experience_app = typer.Typer(help="Experience archive", no_args_is_help=True)
app.add_typer(experience_app, name="experience")
skill_app = typer.Typer(help="Skill registry operations")
ev_app = typer.Typer(help="Skill evolution gates")
task_app = typer.Typer(help="Authorized XBOW and Range task catalogs")
app.add_typer(skill_app, name="skill")
app.add_typer(ev_app, name="evolution")
app.add_typer(task_app, name="tasks")


records_app = typer.Typer(help="历史记录的检查、导入与重建。")
app.add_typer(records_app, name="records")


@app.command()
def validate(challenge_dir: Path):
    """校验题目配置、附件路径、预算与 validator 引用。"""
    try:
        loaded = LocalChallengeAdapter().load(challenge_dir)
    except ChallengeValidationError as exc:
        typer.echo(f"[INVALID] {exc}")
        raise typer.Exit(code=1)
    typer.echo(f"[OK] {loaded.spec.challenge_id}: {loaded.spec.title}")
    typer.echo(f"  attachments: {len(loaded.attachments)}, network: {loaded.spec.runtime.network_profile}")
    typer.echo(f"  profile: {loaded.spec.runtime.profile}, validator: {loaded.spec.flag.validator_ref}")


@app.command()
def solve(
    challenge_dir: Path,
    model: Optional[str] = typer.Option(None, "--model", help="model config name"),
    mock: bool = typer.Option(False, "--mock", help="use deterministic mock LLM (no API key)"),
    max_steps: Optional[int] = typer.Option(None, "--max-steps"),
    thinking: Optional[bool] = typer.Option(None, "--thinking/--no-thinking"),
    network_profile: Optional[str] = typer.Option(None, "--network-profile"),
    allow_target: list[str] = typer.Option([], "--allow-target"),
    mock_script: Optional[Path] = typer.Option(None, "--mock-script"),
    budget_profile: Optional[str] = typer.Option(None, "--budget-profile",
                                                 help="预算档案名（默认 default；真实模型批次用 real_model）"),
    reflect: bool = typer.Option(False, "--reflect", help="运行结束后自动沉淀经验"),
    as_json: bool = typer.Option(False, "--json", help="输出机器可读摘要"),
):
    """对本地题目运行完整解题闭环。"""
    settings = Settings.load()
    # Explicit switches validation: a remote target requires allow-target.
    if network_profile == "authorized_remote" and not allow_target:
        raise typer.BadParameter("--allow-target is required for remote mode")

    try:
        LocalChallengeAdapter().load(challenge_dir)
    except ChallengeValidationError as exc:
        typer.echo(f"[INVALID] {exc}")
        raise typer.Exit(code=1)
    if mock and mock_script is None:
            mock_script = settings.mock_script_path()

    # One unified path: register the task, create the run, read the persisted result.
    from .service.run_service import RunService
    service = RunService(settings, recover=False)
    try:
        task = service.register_task(challenge_dir, model=model)
        snap, _ = service.create_run(
            task["task_id"], model_profile=model, thinking_override=thinking,
            mock=mock, mock_script=mock_script, max_steps=max_steps,
            network_profile=network_profile, allow_targets=list(allow_target),
            budget_profile=budget_profile)
        final = service.wait(snap["run_id"], timeout=_run_timeout(settings, budget_profile))
    finally:
        service.close()
    _print_run_result(settings, final, mock=mock, as_json=as_json)
    if reflect and not mock:
        _reflect_runs(settings, [(str(final.get("run_id") or ""), None)],
                      model=model, promote=True)


@task_app.command("list")
def tasks_list(
    catalog: Path = typer.Option(..., "--catalog", help="xbow or range task JSON"),
    level: Optional[int] = typer.Option(None, "--level"),
):
    """列出授权任务清单，不访问目标。"""
    settings = Settings.load()
    adapter = TaskCatalogAdapter(settings.project_root)
    try:
        loaded = adapter.load(catalog)
    except (OSError, ValueError) as exc:
        typer.echo(f"[INVALID] {exc}")
        raise typer.Exit(code=1)
    for task in loaded.tasks:
        if level is not None and task.level != level:
            continue
        target = task.url or task.entry or ""
        label = task.name or task.goal or ""
        typer.echo(f"{task.id}\t{target}\t{label}")


@task_app.command("solve")
def tasks_solve(
    catalog: Path = typer.Option(..., "--catalog", help="xbow or range task JSON"),
    task_id: str = typer.Option(..., "--task", help="catalog task id"),
    model: Optional[str] = typer.Option(None, "--model", help="model config name"),
    mock: bool = typer.Option(False, "--mock", help="use deterministic mock LLM"),
    max_steps: Optional[int] = typer.Option(None, "--max-steps"),
    thinking: Optional[bool] = typer.Option(None, "--thinking/--no-thinking"),
    mock_script: Optional[Path] = typer.Option(None, "--mock-script"),
    budget_profile: Optional[str] = typer.Option(None, "--budget-profile",
                                                 help="预算档案名（默认 default；真实模型批次用 real_model）"),
    reflect: bool = typer.Option(False, "--reflect", help="运行结束后自动沉淀经验"),
    as_json: bool = typer.Option(False, "--json", help="输出机器可读摘要"),
):
    """通过统一入口运行一条授权 Web 任务。"""
    settings = Settings.load()
    adapter = TaskCatalogAdapter(settings.project_root)
    try:
        catalog_data = adapter.load(catalog)
        task = adapter.find(catalog_data, task_id)
    except (OSError, ValueError, KeyError) as exc:
        typer.echo(f"[INVALID] {exc}")
        raise typer.Exit(code=1)

    if mock and mock_script is None:
            mock_script = settings.mock_script_path()
    target = task.url or task.entry or ""
    # A Range deliverable sits on a service the entry can reach, so the scope is
    # the entry host and its /24 - not the single entry URL.
    allow_targets = [target]
    subnet = subnet_of(target)
    if catalog_data.mode == "range" and subnet:
        allow_targets.append(subnet)
    # A Range run chains four phases; the single-target budget would cut it off.
    if budget_profile is None and catalog_data.mode == "range":
        budget_profile = "range"

    # One unified path: register the task, create the run, read the persisted result.
    from .service.run_service import RunService
    service = RunService(settings, recover=False)
    try:
        registered = service.register_catalog_task(catalog, task_id, model=model)
        snap, _ = service.create_run(
            registered["task_id"], model_profile=model, thinking_override=thinking,
            mock=mock, mock_script=mock_script, max_steps=max_steps,
            network_profile="authorized_remote", allow_targets=allow_targets,
            budget_profile=budget_profile)
        final = service.wait(snap["run_id"], timeout=_run_timeout(settings, budget_profile))
    finally:
        service.close()
    _print_run_result(settings, final, mock=mock, as_json=as_json)
    if reflect and not mock:
        _reflect_runs(settings, [(str(final.get("run_id") or ""), None)],
                      model=model, promote=True)


@task_app.command("eval")
def tasks_eval(
    catalog: Path = typer.Option(..., "--catalog", help="xbow or range task JSON"),
    limit: Optional[int] = typer.Option(None, "--limit"),
    level: Optional[int] = typer.Option(None, "--level"),
    model: Optional[str] = typer.Option(None, "--model"),
    mock: bool = typer.Option(False, "--mock/--no-mock"),
    max_steps: int = typer.Option(12, "--max-steps"),
    mock_script: Optional[Path] = typer.Option(None, "--mock-script"),
    budget_profile: Optional[str] = typer.Option(None, "--budget-profile",
                                                 help="预算档案名（默认 default）"),
):
    """批量评测任务清单，输出步数、重复率、非法动作率和失败类别。"""
    from .evaluation.task_runner import TaskEvalRunner

    runner = TaskEvalRunner(
        catalog_path=catalog,
        settings=Settings.load(),
        model=model,
        mock=mock,
        mock_script=mock_script,
        limit=limit,
        level=level,
        max_steps=max_steps,
        budget_profile=budget_profile,
    )
    typer.echo(json.dumps(runner.run(), ensure_ascii=False, indent=2))


def _run_timeout(settings: Settings, budget_profile: str | None = None) -> float:
    """Wait long enough for the run's own budget, then report whatever is stored.

    The wall clock comes from the profile the run was created with: waiting for
    the global default would abandon a `range` run (2700 s) at 1980 s and then
    close the database under a thread that is still writing.
    """
    try:
        profile = settings.budget_profile(budget_profile or "default")
    except ValueError:
        profile = settings.budget_profile("default")
    limit = int(profile.get("max_wall_time_s", 1800))
    return float(limit) + 180.0


def _print_run_result(settings: Settings, final: dict, mock: bool = False,
                      as_json: bool = False) -> None:
    """Print the persisted outcome of a run.

    The machine readable form keeps the process exit and the run outcome apart:
    the exit code says the command ran, the outcome says what the run achieved.
    """
    if as_json:
        payload = {
            "process_exit": 0,
            "run_id": final.get("run_id"),
            "run_outcome": final.get("status"),
            "verification_status": final.get("verification_status"),
            "flag_status": final.get("flag_status"),
            "stop_code": final.get("stop_code"),
            "report": str(_run_dir(settings, str(final.get("run_id")), mock=mock) / "report.md"),
        }
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    typer.echo(f"run_id: {final.get('run_id')}")
    typer.echo(f"status: {final.get('status')}")
    typer.echo(f"flag_status: {final.get('flag_status')}")
    typer.echo(f"verification: {final.get('verification_status')}")
    typer.echo(f"stop_code: {final.get('stop_code') or 'n/a'}")
    if final.get("final_answer"):
        typer.echo(f"answer: {final['final_answer']}")
    typer.echo(f"report: {_run_dir(settings, str(final.get('run_id')), mock=mock) / 'report.md'}")


def _run_dir(settings: Settings, run_id: str, mock: bool = False) -> Path:
    """Where the run directory of this run actually is."""
    roots = [settings.test_root] if mock else []
    roots += [settings.runs_root, settings.test_root, settings.legacy_runs_root]
    for root in roots:
        candidate = root / run_id
        if candidate.exists():
            return candidate
    return settings.runs_root / run_id


@app.command("register-task")
def register_task(challenge_dir: Path, model: Optional[str] = typer.Option(None, "--model")):
    """登记一个本地题目为固定版本任务（供正式 Run 引用）。"""
    service = RunService(recover=False)
    try:
        task = service.register_task(challenge_dir, model=model)
    finally:
        service.close()
    typer.echo(f"task_id: {task['task_id']}\tchallenge: {task['challenge_id']}\tdigest: {task['challenge_digest'][:12]}")


@app.command("runs")
def runs_list(
    status: Optional[str] = typer.Option(None, "--status"),
    challenge: Optional[str] = typer.Option(None, "--challenge"),
    limit: int = typer.Option(20, "--limit"),
    offset: int = typer.Option(0, "--offset"),
):
    """列出正式仓库中的真实运行（Mock 记录不在其中）。"""
    service = RunService(recover=False)
    try:
        page = service.list_runs(status=status, challenge_id=challenge, limit=limit, offset=offset)
    finally:
        service.close()
    typer.echo(f"total: {page['total']}")
    for run in page["items"]:
        typer.echo(f"{run['run_id']}\t{run['challenge_id']:<12}\t{run['status']:<20}\t"
                   f"{run['verification_status']:<13}\t{run['source']}\t{run['reason'] or ''}")


@app.command("experiment")
def experiment(
    challenges: list[Path] = typer.Option([], "--challenge", help="本地题目目录（可重复）"),
    repeats: int = typer.Option(1, "--repeats"),
    model: Optional[str] = typer.Option(None, "--model"),
    max_steps: int = typer.Option(20, "--max-steps"),
    mock: bool = typer.Option(False, "--mock"),
    mock_script: Optional[Path] = typer.Option(None, "--mock-script"),
    groups: str = typer.Option("A,B,C", "--groups"),
    out: Optional[Path] = typer.Option(None, "--out", help="把报告写入文件"),
):
    """固定协议的 A/B/C 对照实验：只改变声明的因子。"""
    from .evaluation.experiment import ExperimentPlan, ExperimentRunner
    plan = ExperimentPlan(task_dirs=list(challenges), repeats=repeats, model=model,
                          max_steps=max_steps, mock=mock, mock_script=mock_script,
                          groups=[g.strip() for g in groups.split(",") if g.strip()])
    mapping = out.with_suffix(".mapping.jsonl") if out is not None else None
    report = ExperimentRunner(plan, mapping_path=mapping).run()
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(payload + "\n", encoding="utf-8")
    typer.echo(payload)


@app.command("migrate")
def migrate_cmd():
    """应用待执行的数据库迁移（版本化，可重复执行）。"""
    from .storage.database import Database
    settings = Settings.load()
    database = Database(settings.runtime_db_path)
    try:
        applied = database.migrate()
    finally:
        database.close()
    typer.echo(f"applied: {applied}" if applied else "no pending migration")


@records_app.command("inspect")
def records_inspect_cmd(
    test: bool = typer.Option(False, "--test", help="检查测试库"),
):
    """查看仓库中记录的来源、状态与缺口。"""
    records_inspect(test=test)


@records_app.command("import")
def records_import_cmd(
    runs_root: Path = typer.Option(Path("runs"), "--runs-root"),
    dry_run: bool = typer.Option(False, "--dry-run"),
):
    """导入历史运行记录：真实运行入库，Mock 排除，同 ID 不同内容报冲突。"""
    import_legacy(runs_root=runs_root, dry_run=dry_run)


@records_app.command("revalidate")
def records_revalidate_cmd(run_id: str = typer.Argument(..., help="要复判的 run_id")):
    """事后复判：追加一条新的验证记录，不改写原始判定。"""
    records_revalidate(run_id)


@records_app.command("rebuild-projections")
def records_rebuild_cmd(
    test: bool = typer.Option(False, "--test"),
):
    """按已存事实重建派生字段；缺失的仍然是缺失。"""
    records_rebuild_projections(test=test)


@app.command("experiment-report")
def experiment_report(
    mapping: Path = typer.Option(..., "--mapping", help="实验的 run→组别 映射文件"),
    challenge: list[str] = typer.Option([], "--challenge", help="只统计这些题目（可重复）"),
    since: Optional[str] = typer.Option(None, "--since", help="只统计该时间之后开始的运行"),
    out: Optional[Path] = typer.Option(None, "--out"),
):
    """按映射重算 A/B/C 对比（实验未跑完也能给出已完成部分的结论）。"""
    from .evaluation.experiment import ExperimentRunner
    from .evaluation.records import record_from_store
    from .evaluation.metrics import compute_metrics

    settings = Settings.load()
    service = RunService(settings, recover=False)
    try:
        store = service.store()
        entries = ExperimentRunner.load_mapping(mapping)
        if entries:
            assignment = {str(entry["run_id"]): str(entry["group"]) for entry in entries}
        else:
            # No mapping file: read the group from what the runs recorded.
            assignment = ExperimentRunner.infer_groups(
                store, only_tasks=set(challenge) or None, since=since)
        rows: dict[str, list[Any]] = {}
        for run_id, group in assignment.items():
            try:
                record = record_from_store(store, run_id)
            except Exception:  # noqa: BLE001 - a run that was never committed is skipped
                continue
            rows.setdefault(group, []).append(record)
    finally:
        service.close()
    groups = {group: compute_metrics(records) for group, records in rows.items()}
    # The per task view shows which task the factors actually changed.
    per_task: dict[str, dict[str, str]] = {}
    for group, records in rows.items():
        for record in records:
            key = record.challenge_id or record.task_id or record.run_id
            per_task.setdefault(key, {})[group] = record.verification_status
    report = {
        "mapping": str(mapping),
        "runs": sum(len(records) for records in rows.values()),
        "order": "interleaved",
        "groups": groups,
        "per_task": per_task,
        "comparison": ExperimentRunner._compare(groups),
        "limitations": [
            "题目是本地构造的带独立裁判的练习题，不代表真实靶场的难度分布。",
            "三组交错执行以抵消供应商负载随时间的变化，但速率限制仍会影响各组。",
            "样本量小；每组的差异需要更多重复才能区分偶然波动与因子影响。",
            "只有带独立裁判的题目参与正确率；只有格式校验的题目按正确性未知处理。",
        ],
    }
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(payload + "\n", encoding="utf-8")
    typer.echo(payload)


@app.command("records-inspect")
def records_inspect(
    test: bool = typer.Option(False, "--test", help="inspect the test repository"),
):
    """查看仓库中记录的来源、状态与缺口。"""
    from .service.records_service import RecordsService
    settings = Settings.load()
    service = RunService(settings, recover=False)
    try:
        summary = RecordsService(service).inspect(test=test)
    finally:
        service.close()
    typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))


@app.command("records-rebuild-projections")
def records_rebuild_projections(
    test: bool = typer.Option(False, "--test", help="rebuild the test repository"),
):
    """按已存事实重建派生字段；缺失的仍然是缺失。"""
    from .service.records_service import RecordsService
    settings = Settings.load()
    service = RunService(settings, recover=False)
    try:
        summary = RecordsService(service).rebuild_projections(test=test)
    finally:
        service.close()
    typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))


@app.command("records-revalidate")
def records_revalidate(run_id: str = typer.Argument(..., help="要复判的 run_id")):
    """事后复判：追加一条新的验证记录，不改写原始判定。"""
    from .service.records_service import RecordsService
    settings = Settings.load()
    service = RunService(settings, recover=False)
    try:
        result = RecordsService(service).revalidate(run_id)
    finally:
        service.close()
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@app.command("metrics-recompute")
def metrics_recompute(
    scope: str = typer.Option("historical", "--scope"),
    version: Optional[str] = typer.Option(None, "--version", help="期望的指标定义版本"),
    test: bool = typer.Option(False, "--test"),
):
    """按当前指标定义重新计算；输出带 metrics_schema_version。"""
    from .evaluation.metrics import METRICS_SCHEMA_VERSION
    from .service.records_service import RecordsService
    settings = Settings.load()
    service = RunService(settings, recover=False)
    try:
        summary = RecordsService(service).metrics(scope=scope, test=test)
    finally:
        service.close()
    if version and version != METRICS_SCHEMA_VERSION:
        typer.echo(f"[WARN] 指标定义版本为 {METRICS_SCHEMA_VERSION}，与请求的 {version} 不同")
    typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))


@app.command("import-legacy")
def import_legacy(
    runs_root: Path = typer.Option(Path("runs"), "--runs-root", help="旧 Run 目录（只读）"),
    dry_run: bool = typer.Option(False, "--dry-run", help="只输出分类与数量，不写入"),
):
    """导入旧 runs/ 记录：真实运行入库，Mock 排除，缺终态进入诊断目录。"""
    from .storage.legacy_import import LegacyImporter
    settings = Settings.load()
    service = RunService(settings, recover=False)
    try:
        importer = LegacyImporter(runs_root, service.store(), settings.import_diagnostics_root)
        summary = importer.run(dry_run=dry_run)
    finally:
        service.close()
    real = summary["real_model"]
    label = "to_import" if dry_run else "imported"
    typer.echo(f"real_model {label}={real['imported']} unchanged={real['unchanged']} events={real['events']}\n"
               f"missing_terminal={real['missing_terminal']} (diagnostics)\n"
               f"test_excluded={summary['test_excluded']} unconfirmed={summary['unconfirmed']}")
    if dry_run:
        typer.echo("(dry run: nothing was written)")
    return summary


@app.command("export")
def export(
    run_id: str,
    out: Path = typer.Option(Path("runs"), "--out", help="导出根目录"),
):
    """把仓库中的 Run 导出为兼容的 runs/<id> 文件布局。"""
    from .storage.export import export_run
    service = RunService(recover=False)
    try:
        target = export_run(service.store(), run_id, out)
    finally:
        service.close()
    typer.echo(f"exported: {target}")


@app.command()
def inspect(run_id: str):
    """查看 Run 的 state 与事件摘要。"""
    settings = Settings.load()
    run_dir = _run_dir(settings, run_id)
    state_path = run_dir / "state.json"
    if not state_path.exists():
        typer.echo(f"[ERROR] run not found: {run_id}")
        raise typer.Exit(code=1)
    state = json.loads(state_path.read_text(encoding="utf-8"))
    typer.echo(f"status: {state['status']}")
    typer.echo(f"flag_status: {state['flag_status']}")
    typer.echo(f"tool_calls: {state['budget']['tool_calls_used']}")
    typer.echo(f"verified_facts: {len(state['context']['verified_facts'])}")


@app.command()
def replay(run_id: str):
    """按序回放事件日志（只读，不重新执行工具）。"""
    from .core.events import EventLog
    run_dir = _run_dir(Settings.load(), run_id)
    log = EventLog(run_dir / "events.jsonl", run_id)
    for e in log.read_all():
        typer.echo(f"{e.seq:04d} {e.event_type.value} {json.dumps(e.data, ensure_ascii=False)[:200]}")
    typer.echo(f"chain_valid: {log.verify_chain()}")


@app.command()
def chain(run_id: str, out: Optional[Path] = typer.Option(None, "--out", help="写入 Markdown 文件")):
    """从事件日志输出链路报告：观察的证据/提示占比、提示取舍、记忆通道写入、投影规模。"""
    from .report.chain import build_report, write_report
    run_dir = _run_dir(Settings.load(), run_id)
    if out is not None:
        path = write_report(run_dir, out)
        typer.echo(f"written: {path}")
        return
    typer.echo(build_report(run_dir))


@app.command()
def resume(run_id: str):
    """恢复中断的 Run：标记 UNKNOWN 工具调用，只读操作可重试。"""
    from .core.events import EventLog
    run_dir = _run_dir(Settings.load(), run_id)
    log = EventLog(run_dir / "events.jsonl", run_id)
    incomplete = log.incomplete_calls()
    typer.echo(f"incomplete tool calls: {len(incomplete)}")
    for e in incomplete:
        typer.echo(f"  seq={e.seq} call_id={e.data.get('tool_call_id')} -> UNKNOWN")
    typer.echo("Non-idempotent operations are NOT auto-replayed (design doc §4.10.3).")


@experience_app.command("archive")
def experience_archive(
    run_id: str = typer.Argument(..., help="要归档的真实模型运行 ID"),
    corpus: Optional[Path] = typer.Option(None, "--corpus", help="经验库目录，默认 indexes/experience_corpus"),
):
    """把一次真实模型运行归档为经验记录（Mock 与人工辅助运行不入库）。"""
    from .evolution.experience_archive import ArchiveError, archive_run

    settings = Settings.load()
    store = settings.open_store(test=False)
    try:
        path = archive_run(store, run_id, corpus or (settings.indexes_root / "experience_corpus"))
    except ArchiveError as exc:
        raise typer.BadParameter(str(exc))
    finally:
        store.close()
    typer.echo(str(path))


def _reflect_gateway(settings, model: Optional[str] = None):
    """The model that does the reflection, or None when it cannot be reached."""
    from .llm.gateway import Gateway

    try:
        model_cfg = dict(settings.model_config(model))
        if not model_cfg:
            return None
        return Gateway.build(model_cfg, mock=False, settings=settings)
    except Exception:  # noqa: BLE001 - a missing backend only costs the model reflection
        return None


def _reflect_runs(settings, entries, *, model: Optional[str] = None,
                  promote: bool = True, min_support: int = 2,
                  min_confidence: float = 0.6,
                  consolidate: bool = False,
                  echo=typer.echo) -> int:
    """Run the experience loop over a list of (run_id, verdict) pairs."""
    from .evolution.experience_pipeline import ExperiencePipeline

    gateway = _reflect_gateway(settings, model)
    pipeline = ExperiencePipeline(settings, gateway=gateway)
    total = 0
    try:
        for run_id, verdict in entries:
            try:
                lessons = pipeline.propose(run_id, verdict=verdict)
                feedback = pipeline.record_feedback(
                    run_id, min_support=min_support,
                    min_confidence=min_confidence, rebuild=False)
            except Exception as exc:  # noqa: BLE001 - one bad run must not stop the batch
                echo(f"[reflect] {run_id}: 失败 {type(exc).__name__}: {exc}")
                continue
            total += len(lessons)
            echo(f"[reflect] {run_id}: {len(lessons)} 条候选经验"
                 + (f"（外部裁定 {verdict}）" if verdict else ""))
            if feedback.get("lessons"):
                echo(f"  反馈: {len(feedback['lessons'])} 条命中经验，"
                     f"verified={feedback.get('verified')}")
            for lesson in lessons:
                echo(f"  - [{lesson.scene}/{lesson.lesson_type.value}] "
                     f"{lesson.cue} → {lesson.next_step}")
        if consolidate:
            merged = pipeline.consolidate(gateway=gateway)
            echo(f"[consolidate] 归纳出 {len(merged)} 条跨任务经验")
        if promote:
            promoted = pipeline.promote(
                min_support=min_support, min_confidence=min_confidence)
            echo(f"[promote] {len(promoted)} 条经验达到支持度阈值（≥{min_support} 个不同题目）")
            _rebuild_retrieval_index(settings)
    finally:
        pipeline.close()
    return total


def _rebuild_retrieval_index(settings) -> None:
    """Keep the derived FTS view in step after a lesson file changes."""
    try:
        from .retrieval.router import RetrievalRouter

        RetrievalRouter(settings).index_all()
    except Exception:  # noqa: BLE001 - the next retrieval rebuilds as well
        pass


@experience_app.command("reflect")
def experience_reflect(
    run_id: Optional[str] = typer.Option(None, "--run", help="要反思的运行 ID"),
    ledger: Optional[Path] = typer.Option(None, "--ledger",
                                           help="JSONL 清单，每行至少含 run_id"),
    verdict_file: Optional[Path] = typer.Option(None, "--verdict-file",
                                                 help="JSON 文件：{run_id: solved|unsolved|invalid_delivery}"),
    verdict: Optional[str] = typer.Option(None, "--verdict",
                                           help="单个运行的外部裁定"),
    model: Optional[str] = typer.Option(None, "--model", help="反思用的模型配置名"),
    limit: Optional[int] = typer.Option(None, "--limit", help="最多处理多少条运行"),
    promote: bool = typer.Option(False, "--promote", help="同时把达标的经验写进知识库"),
    consolidate: bool = typer.Option(False, "--consolidate", help="先让模型归纳同类的候选经验"),
    min_support: int = typer.Option(2, "--min-support", help="提升所需的不同任务数"),
    min_confidence: float = typer.Option(0.6, "--min-confidence", help="提升所需的最低置信度"),
):
    """从已结束的运行里提炼场景级经验（成功与失败都要）。"""
    if not run_id and not ledger:
        raise typer.BadParameter("需要 --run 或 --ledger")
    settings = Settings.load()

    verdicts: dict[str, str] = {}
    if verdict_file:
        try:
            verdicts = json.loads(verdict_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise typer.BadParameter(f"读不到裁定文件: {exc}")
        if not isinstance(verdicts, dict):
            raise typer.BadParameter("裁定文件必须是 {run_id: verdict} 形式")

    entries: list[tuple[str, str | None]] = []
    if run_id:
        entries.append((run_id, verdict or verdicts.get(run_id)))
    if ledger:
        try:
            for line in ledger.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                identifier = str(row.get("run_id") or "")
                if not identifier:
                    continue
                entries.append((identifier, row.get("verdict") or verdicts.get(identifier)))
        except (OSError, ValueError) as exc:
            raise typer.BadParameter(f"读不到清单: {exc}")
    if limit:
        entries = entries[:limit]

    _reflect_runs(settings, entries, model=model, promote=promote, min_support=min_support,
                  min_confidence=min_confidence, consolidate=consolidate)


@experience_app.command("consolidate")
def experience_consolidate(
    model: Optional[str] = typer.Option(None, "--model", help="归纳用的模型配置名"),
    min_members: int = typer.Option(2, "--min-members", help="一组至少几条才归纳"),
    promote: bool = typer.Option(False, "--promote", help="归纳后一起写进知识库"),
    min_support: int = typer.Option(2, "--min-support", help="提升所需的不同任务数"),
    min_confidence: float = typer.Option(0.6, "--min-confidence", help="提升所需的最低置信度"),
):
    """把讲同一件事的候选经验归纳成一条（换一道题仍然成立的那种）。"""
    settings = Settings.load()
    gateway = _reflect_gateway(settings, model)
    from .evolution.experience_pipeline import ExperiencePipeline

    pipeline = ExperiencePipeline(settings, gateway=gateway)
    try:
        merged = pipeline.consolidate(gateway=gateway, min_members=min_members)
        for record in merged:
            typer.echo(f"[consolidate] [{record.get('scene')}/{record.get('type')}] "
                       f"{record.get('cue')}")
        typer.echo(f"归纳出 {len(merged)} 条跨任务经验")
        if promote:
            promoted = pipeline.promote(
                min_support=min_support, min_confidence=min_confidence)
            typer.echo(f"[promote] {len(promoted)} 条经验达到支持度阈值")
            _rebuild_retrieval_index(settings)
    finally:
        pipeline.close()


@experience_app.command("promote")
def experience_promote(
    min_support: int = typer.Option(2, "--min-support", help="提升所需的不同任务数"),
    min_confidence: float = typer.Option(0.6, "--min-confidence", help="提升所需的最低置信度"),
    dry_run: bool = typer.Option(False, "--dry-run", help="只报告，不写知识库"),
):
    """把被多个不同任务支持的候选经验写进知识库。"""
    from .evolution.experience_pipeline import ExperiencePipeline

    pipeline = ExperiencePipeline(Settings.load())
    try:
        promoted = pipeline.promote(
            min_support=min_support, min_confidence=min_confidence, dry_run=dry_run)
        for record in promoted:
            typer.echo(f"[promote] [{record.get('scene')}/{record.get('type')}] "
                       f"{record.get('cue')}")
        typer.echo(f"{'将写入' if not dry_run else '待写入'} {len(promoted)} 条经验")
        if not dry_run:
            _rebuild_retrieval_index(pipeline.settings)
    finally:
        pipeline.close()


@experience_app.command("lessons")
def experience_lessons(
    scene: Optional[str] = typer.Option(None, "--scene", help="场景类，如 web-sqli"),
    query: Optional[str] = typer.Option(None, "--query", help="关键词"),
    as_json: bool = typer.Option(False, "--json", help="输出机器可读结果"),
):
    """读出已经沉淀到知识库里的场景经验。"""
    from .evolution.experience_pipeline import ExperiencePipeline

    pipeline = ExperiencePipeline(Settings.load())
    try:
        rows = pipeline.lessons(scene=scene, query=query)
    finally:
        pipeline.close()
    if as_json:
        typer.echo(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    for row in rows:
        typer.echo(f"[{row.get('scene')}] {row.get('cue')}")
        typer.echo(f"    经验: {row.get('lesson')}")
        typer.echo(f"    下一步: {row.get('next_step')}")
    typer.echo(f"共 {len(rows)} 条")


@experience_app.command("status")
def experience_status():
    """候选池与知识库的现状。"""
    from .evolution.experience_pipeline import ExperiencePipeline

    pipeline = ExperiencePipeline(Settings.load())
    try:
        status = pipeline.status()
    finally:
        pipeline.close()
    typer.echo(f"候选池: {status['candidates']} 条（已提升 {status['promoted']}，"
               f"待定 {status['pending']}，归纳 {status['consolidated']}，"
               f"待复核 {status['pending_review']}）")
    typer.echo(f"已处理运行: {status['processed_runs']}")
    for scene, count in sorted(status["by_scene"].items()):
        typer.echo(f"  {scene}: {count}")
    effectiveness = status.get("effectiveness") or {}
    matched = effectiveness.get("matched") or {}
    unmatched = effectiveness.get("unmatched") or {}
    typer.echo(
        "经验效果: "
        f"命中 {matched.get('verified', 0)}/{matched.get('runs', 0)} 成功"
        f"（平均 {matched.get('avg_steps', 0)} 步），"
        f"未命中 {unmatched.get('verified', 0)}/{unmatched.get('runs', 0)} 成功"
        f"（平均 {unmatched.get('avg_steps', 0)} 步）")
    typer.echo(f"候选文件: {status['candidate_file']}")
    for path in status["lesson_files"]:
        typer.echo(f"知识文件: {path}")


@experience_app.command("sync")
def experience_sync(
    since: Optional[str] = typer.Option(
        None, "--since", help="只补跑该时间之后的运行（ISO 日期/时间）"),
    limit: Optional[int] = typer.Option(None, "--limit", help="本次最多补跑多少条运行"),
    model: Optional[str] = typer.Option(None, "--model", help="反思用的模型配置名"),
    force: bool = typer.Option(False, "--force", help="忽略运行指纹，强制重新反思"),
    consolidate: bool = typer.Option(False, "--consolidate", help="结束后归纳同类候选"),
    promote: bool = typer.Option(True, "--promote/--no-promote",
                                 help="把达标经验写进知识库"),
    min_support: int = typer.Option(2, "--min-support", help="提升所需的不同题目数"),
    min_confidence: float = typer.Option(0.6, "--min-confidence", help="提升所需的最低置信度"),
):
    """补齐历史真实运行的自动反思与经验反馈（跳过 Mock 与人工辅助运行）。"""
    from datetime import datetime

    from .evolution.experience_pipeline import ExperiencePipeline
    from .storage.repository import TERMINAL_STATUSES

    if limit is not None and limit < 1:
        raise typer.BadParameter("--limit 必须大于 0")
    cutoff = None
    if since:
        try:
            cutoff = datetime.fromisoformat(since)
        except ValueError as exc:
            raise typer.BadParameter(f"无效的 --since: {since}") from exc
        if cutoff.tzinfo is None:
            cutoff = cutoff.replace(tzinfo=datetime.now().astimezone().tzinfo)

    settings = Settings.load()
    gateway = _reflect_gateway(settings, model)
    store = settings.open_store(test=False)
    pipeline = ExperiencePipeline(settings, store=store, gateway=gateway)
    processed = pipeline._load_processed()
    selected: list[str] = []
    skipped = 0
    try:
        for run in store.list_runs(limit=100_000):
            status = str(run.get("status") or "").upper()
            if status not in TERMINAL_STATUSES:
                continue
            if str(run.get("execution_origin") or "") != "real_model":
                skipped += 1
                continue
            if str(run.get("interaction") or "autonomous") != "autonomous":
                skipped += 1
                continue
            if cutoff is not None:
                created = str(run.get("created_at") or "")
                try:
                    created_at = datetime.fromisoformat(created)
                except ValueError:
                    skipped += 1
                    continue
                if created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=cutoff.tzinfo)
                if created_at < cutoff:
                    skipped += 1
                    continue
            run_id = str(run.get("run_id") or "")
            if not run_id:
                continue
            if not force:
                previous = processed.get(run_id) if isinstance(processed.get(run_id), dict) else {}
                if previous.get("fingerprint") == pipeline.run_fingerprint(run_id):
                    skipped += 1
                    continue
            selected.append(run_id)
            if limit is not None and len(selected) >= limit:
                break

        total_lessons = 0
        total_feedback = 0
        for run_id in selected:
            try:
                lessons = pipeline.propose(run_id, force=force)
                feedback = pipeline.record_feedback(
                    run_id, store=store, min_support=min_support,
                    min_confidence=min_confidence, rebuild=False)
            except Exception as exc:  # noqa: BLE001 - one bad run must not stop the batch
                typer.echo(f"[sync] {run_id}: 失败 {type(exc).__name__}: {exc}")
                continue
            total_lessons += len(lessons)
            total_feedback += len(feedback.get("lessons") or [])
            typer.echo(
                f"[sync] {run_id}: 候选 {len(lessons)}，反馈 {len(feedback.get('lessons') or [])}，"
                f"verified={feedback.get('verified')}")
        if consolidate and gateway is not None:
            merged = pipeline.consolidate(gateway=gateway)
            typer.echo(f"[consolidate] {len(merged)} 条")
        promoted = (
            pipeline.promote(min_support=min_support, min_confidence=min_confidence)
            if promote else []
        )
        if promote:
            _rebuild_retrieval_index(settings)
        typer.echo(
            f"[sync] 处理 {len(selected)} 条，跳过 {skipped} 条，"
            f"新增候选 {total_lessons}，反馈命中 {total_feedback}，"
            f"已提升 {len(promoted)}")
    finally:
        pipeline.close()


@experience_app.command("audit")
def experience_audit(
    as_json: bool = typer.Option(False, "--json", help="输出完整机器可读报告"),
):
    """检查候选池、作用域闸门、独立支持度与知识文件是否漂移。"""
    from .evolution.experience_pipeline import ExperiencePipeline

    pipeline = ExperiencePipeline(Settings.load())
    try:
        report = pipeline.audit()
    finally:
        pipeline.close()
    if as_json:
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
        return
    typer.echo(
        f"审计: {'OK' if report['ok'] else 'FAIL'}；候选 {report['candidates']}，"
        f"活跃 {report['active']}，待复核 {report['pending_review']}，"
        f"问题 {len(report['issues'])}")
    for issue in report["issues"][:50]:
        typer.echo("  - " + json.dumps(issue, ensure_ascii=False))
    if len(report["issues"]) > 50:
        typer.echo(f"  ... 另有 {len(report['issues']) - 50} 项")
    if not report["ok"]:
        raise typer.Exit(code=1)


@experience_app.command("cleanup")
def experience_cleanup(
    min_support: int = typer.Option(2, "--min-support", help="提升所需的不同题目数"),
    min_confidence: float = typer.Option(0.6, "--min-confidence", help="提升所需的最低置信度"),
):
    """清理历史污染：回填 challenge_id、去重、删单成员归纳并重建经验文件。"""
    from .evolution.experience_pipeline import ExperiencePipeline

    settings = Settings.load()
    pipeline = ExperiencePipeline(settings)
    try:
        result = pipeline.cleanup(
            min_support=min_support, min_confidence=min_confidence)
    finally:
        pipeline.close()
    _rebuild_retrieval_index(settings)
    removed_reasons: dict[str, int] = {}
    for item in result.get("removed") or []:
        reason = str(item.get("reason") or "unknown").split(":", 1)[0]
        removed_reasons[reason] = removed_reasons.get(reason, 0) + 1
    typer.echo(
        f"[cleanup] 移除 {len(result.get('removed') or [])} 条，"
        f"合并 {len(result.get('merged') or [])} 条，"
        f"剩余 {result.get('remaining', 0)} 条，提升 {result.get('promoted', 0)} 条")
    for reason, count in sorted(removed_reasons.items()):
        typer.echo(f"  - {reason}: {count}")


@app.command()
def serve(
    host: str = typer.Option("", "--host", help="监听地址；默认取 config/console.yaml"),
    port: int = typer.Option(0, "--port", help="监听端口；默认取 config/console.yaml"),
    reload: bool = typer.Option(False, "--reload"),
):
    """启动 Web 工作台（FastAPI + 静态前端）。"""
    import uvicorn

    from .api.app import create_app

    # The console reads the project's .env: a console that reports "no model
    # configured" while the runs talk to a model is lying.
    settings = Settings.load(env_file=True)
    bind_host = host or str(settings.console_setting("api", "host", "127.0.0.1"))
    bind_port = port or int(settings.console_setting("api", "port", 8765))
    # The API has no authentication: every run, artifact and event it serves is
    # readable by whoever can reach the port. A loopback bind is the default for
    # that reason, so binding anywhere else has to be asked for on purpose.
    if bind_host not in ("127.0.0.1", "localhost", "::1") \
            and os.environ.get("CTF_HARNESS_ALLOW_PUBLIC") != "1":
        raise typer.BadParameter(
            f"refusing to bind {bind_host}: the console has no authentication. "
            "Set CTF_HARNESS_ALLOW_PUBLIC=1 to accept that, or bind 127.0.0.1.")
    app = create_app(settings)
    typer.echo(f"CTF Harness Console: http://{bind_host}:{bind_port}")
    uvicorn.run(app, host=bind_host, port=bind_port, log_level="info")


@app.command()
def eval(
    suite: str = typer.Option("eval/smoke", "--suite"),
    k: int = typer.Option(1, "--k"),
    mock: bool = typer.Option(True, "--mock/--no-mock"),
):
    """运行评测套件，输出 pass@1/pass@k 与检索指标。"""
    from .evaluation.runner import EvalRunner
    settings = Settings.load()
    runner = EvalRunner(settings.project_root / suite, settings=settings)
    metrics = runner.run(k=k, mock=mock)
    typer.echo(json.dumps(metrics, ensure_ascii=False, indent=2))


@skill_app.command("lint")
def skill_lint(directory: Optional[Path] = typer.Option(None, "--dir")):
    """校验 Skill Manifest schema 与版本。"""
    from .skills.lint import lint_all
    directory = directory or Settings.load().skill_registry_root
    report = lint_all(directory)
    for item in report:
        typer.echo(f"{'OK' if item['ok'] else 'FAIL'} {item['name']}: {item.get('detail', '')}")
    if not all(i["ok"] for i in report):
        raise typer.Exit(code=1)


@ev_app.command("gate")
def evolution_gate(candidate_dir: Path):
    """对候选 Skill 运行验证门控（静态检查→沙箱→Holdout→回归→审批）。"""
    from .evolution.promotion import PromotionGate
    gate = PromotionGate()
    decision = gate.evaluate(candidate_dir)
    typer.echo(json.dumps(decision, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    app()
