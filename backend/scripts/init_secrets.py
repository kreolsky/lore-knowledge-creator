"""Generate an install's internal secrets before the services that share them boot.

Run by the compose `secrets-init` one-shot on every `up` (from /app,
writing under /secrets):

    python -m scripts.init_secrets

`surreal/pass` (root), `app/surreal-pass` (the app user) and
`harness/driver_secret` are random, created once and never rewritten.
`surreal/init.surql` is re-rendered every run and SurrealDB imports it at start,
so both passwords always equal their files. `root` is for ops scripts only; the
backend and worker sign in as the namespace-level user config.SURREAL_USER and
see only the `app` and `harness` dirs (config.infra SURREAL_PASS_FILE).
There is no env leg: wiring between Lore's own components is not configuration.
"""

from pathlib import Path

from instance_secret import ensure_key

import config


def _surql_string(value: str) -> str:
    """A single-quoted SurrealQL string literal."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def app_user_surql(namespace: str, password: str) -> str:
    """The statements that define the app's sign-in user on `namespace`.

    Shared by secrets-init (the live namespace) and the test suite (lore_test).
    """
    # INVARIANT(security): the app user is NAMESPACE-level, never ROOT. Why: a
    # flaw in any query the app runs can then reach only Lore's own namespace —
    # not other namespaces, root users or the server; a DATABASE-level user
    # would be tighter but cannot create/drop the scratch database the boot
    # schema-drift report renders into (db_schema._reference_schema).
    return (
        f"DEFINE NAMESPACE IF NOT EXISTS {namespace};\n"
        f"USE NS {namespace};\n"
        f"DEFINE USER OVERWRITE {config.SURREAL_USER} ON NAMESPACE "
        f"PASSWORD {_surql_string(password)} ROLES OWNER;\n"
    )


def _migrate_app_pass(legacy: Path, target: Path) -> None:
    """Carry an install's existing app password from `surreal/app-pass` to its
    own dir, so the database user keeps the value it already has.

    WHY copy, not move: a rollback (previous compose + image together) still
    reads the legacy file; it stays in the `surreal` subpath, which no app
    container mounts on prod/public.
    """
    if target.exists() or not legacy.is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(legacy.read_bytes())
    target.chmod(0o600)


def init_surreal(root: Path) -> None:
    """Ensure the database passwords under `root` and render the SurrealDB import file.

    # INVARIANT(security): the password exists ONLY as the generated (or
    # operator-seeded) file — env is ignored, an existing file is kept.
    # Why: a second password source is a way for the file and the running
    # database to disagree, which locks the backend out of its own database;
    # OVERWRITE re-asserts the FILE's password on every start, so the pair
    # cannot drift.
    """
    password = ensure_key(root / config.SURREAL_ROOT_PASS_FILE.relative_to("/secrets"))
    app_pass_file = root / config.SURREAL_PASS_FILE.relative_to("/secrets")
    _migrate_app_pass(root / "surreal" / "app-pass", app_pass_file)
    app_password = ensure_key(app_pass_file)
    init = root / "surreal" / "init.surql"
    init.parent.mkdir(parents=True, exist_ok=True)
    init.write_text(
        f"DEFINE USER OVERWRITE root ON ROOT PASSWORD {_surql_string(password)} ROLES OWNER;\n"
        + app_user_surql(config.SURREAL_NS, app_password)
    )
    init.chmod(0o600)


def init_secrets(root: Path) -> None:
    """Ensure every internal secret under `root`: the database pair and the
    driver secret the backend and the harness share."""
    init_surreal(root)
    ensure_key(root / "harness" / "driver_secret")


if __name__ == "__main__":
    init_secrets(Path("/secrets"))
