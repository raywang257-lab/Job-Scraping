from __future__ import annotations

import json
import logging

import typer

from .bridge import run_bridge
from .config import get_settings
from .db import init_db, session_scope
from .feishu import FeishuSyncService, LarkBitableGateway, setup_feishu_base
from .service import run_source as execute_source
from .service import seed_sources

app = typer.Typer(no_args_is_help=True, help="Job-Scraping operational commands")


@app.command("init-db")
def init_database() -> None:
    init_db()
    with session_scope() as session:
        seed_sources(session)
    typer.echo("database initialized")


@app.command("run-source")
def run_source(source_key: str) -> None:
    init_db()
    with session_scope() as session:
        run = execute_source(session, source_key)
        typer.echo(
            json.dumps(
                {
                    "run_id": run.run_id,
                    "status": run.status,
                    "created": run.created_count,
                    "updated": run.updated_count,
                    "deactivated": run.deactivated_count,
                    "errors": run.error_summary,
                },
                ensure_ascii=False,
            )
        )


@app.command("bridge-wechat")
def bridge_wechat(batch_size: int = typer.Option(100, min=1, max=500)) -> None:
    logging.basicConfig(level=logging.INFO)
    typer.echo(json.dumps(run_bridge(batch_size=batch_size), ensure_ascii=False))


@app.command("setup-feishu")
def setup_feishu() -> None:
    """Create the Base and four linked tables; prints env values without editing local secrets."""
    typer.echo(json.dumps(setup_feishu_base(), ensure_ascii=False, indent=2))


@app.command("sync-feishu")
def sync_feishu() -> None:
    init_db()
    settings = get_settings()
    gateway = LarkBitableGateway(settings)
    with session_scope() as session:
        result = FeishuSyncService(gateway, settings).sync_all(session)
    typer.echo(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    app()
