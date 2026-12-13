import pytest
from conftest import make_app

from orbital_cli import manifest
from orbital_cli.errors import CliError, ExitCode

FULL = """
slug = "sales"
repo_url = "https://github.com/acme/sales"
branch = "prod"
main_file = "app.py"
public = false
allowed_groups = ["sales"]
tags = ["Team:Sales"]

[hibernate]
enabled = true
after_seconds = 3600

[poll]
enabled = true
interval_seconds = 300
"""


def test_parse_flattens_tables_and_defaults_type():
    spec = manifest.parse(FULL)
    assert spec == {
        "slug": "sales",
        "repo_url": "https://github.com/acme/sales",
        "branch": "prod",
        "main_file": "app.py",
        "public": False,
        "allowed_groups": ["sales"],
        "tags": ["Team:Sales"],
        "hibernate_enabled": True,
        "hibernate_after_seconds": 3600,
        "poll_enabled": True,
        "poll_interval_seconds": 300,
        "app_type": "streamlit",
    }


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('repo_url = "x"', "missing required key 'slug'"),
        ('slug = "a"', "missing required key 'repo_url'"),
        ('slug = "a"\nrepo_url = "x"\nfoo = 1', "unknown key 'foo'"),
        ('slug = "a"\nrepo_url = "x"\npublic = "yes"', "public must be a bool"),
        ('slug = "a"\nrepo_url = "x"\ntags = [1]', "tags must be a list of strings"),
        ('slug = "a"\nrepo_url = "x"\napp_type = "php"', "app_type must be one of"),
        ('slug = "a"\nrepo_url = "x"\nbuild_command = "npm run b"', "does not apply to streamlit"),
        ('slug = "a"\nrepo_url = "x"\napp_type = "static"\nmain_file = "a.py"', "does not apply"),
        ('slug = "a"\nrepo_url = "x"\n[hibernate]\nafter_seconds = true', "must be a int"),
        ('slug = "a"\nrepo_url = "x"\n[hibernate]\nafter_seconds = 0', "must be positive"),
        ('slug = "a"\nrepo_url = "x"\n[hibernate]\nidle = 1', "unknown key hibernate.idle"),
        ('slug = "a"\nrepo_url = "x"\nhibernate = 1', "[hibernate] must be a table"),
        ('slug = "a"\nrepo_url = "x"\nsecrets_toml = "k=1"', "secrets don't belong"),
        ('slug = "a"\nrepo_url = "x"\n[secrets]\nk = 1', "secrets don't belong"),
        ("slug = ", "invalid TOML"),
    ],
)
def test_parse_rejects(text, message):
    with pytest.raises(CliError) as e:
        manifest.parse(text)
    assert e.value.code == ExitCode.USAGE
    assert message in e.value.message


def test_git_credential_is_a_name():
    spec = manifest.parse('slug = "a"\nrepo_url = "x"\ngit_credential = "team-github"')
    assert spec["git_credential"] == "team-github"
    with pytest.raises(CliError, match="git_credential must be a str"):
        manifest.parse('slug = "a"\nrepo_url = "x"\ngit_credential = 1')


def test_plan_compares_git_credential_names():
    spec = manifest.parse(
        'slug = "demo"\nrepo_url = "https://github.com/x/y"\ngit_credential = "gh"'
    )
    plan = manifest.plan(spec, make_app(git_credential_name="gh"), redeploy=False)
    assert plan.action == "none"
    plan = manifest.plan(spec, make_app(git_credential_name=None), redeploy=False)
    assert plan.changes == {"git_credential": {"from": None, "to": "gh"}}
    assert not plan.rebuild_by_patch  # a credential alone doesn't rebuild
    # "" means none: a public repository
    none = manifest.parse('slug = "demo"\nrepo_url = "https://github.com/x/y"\ngit_credential = ""')
    assert manifest.plan(none, make_app(git_credential_name=None), redeploy=False).action == "none"


def test_storage_size():
    """Persistent storage (issue #360): streamlit only; 1024Mi is the 1Gi
    the server may show, so no change; growing it changes the setting
    without a rebuild."""
    base = 'slug = "demo"\nrepo_url = "https://github.com/x/y"\n'
    spec = manifest.parse(base + 'storage_size = "1Gi"')
    assert spec["storage_size"] == "1Gi"
    assert manifest.plan(spec, make_app(storage_size="1Gi"), redeploy=False).action == "none"
    assert manifest.plan(spec, make_app(storage_size="1024Mi"), redeploy=False).action == "none"
    plan = manifest.plan(spec, make_app(storage_size=None), redeploy=False)
    assert plan.changes == {"storage_size": {"from": None, "to": "1Gi"}}
    assert not plan.rebuild_by_patch and not plan.redeploy
    assert plan.reason == "no redeploy (--no-redeploy); the app restarts with its new storage"
    # left to the server, which says what's wrong
    odd = manifest.parse(base + 'storage_size = "1G"')
    assert manifest.plan(odd, make_app(storage_size="1Gi"), redeploy=False).action == "update"
    with pytest.raises(CliError, match="storage_size does not apply to static apps"):
        manifest.parse('slug = "a"\nrepo_url = "x"\napp_type = "static"\nstorage_size = "1Gi"')
    with pytest.raises(CliError, match="storage_size must be a str"):
        manifest.parse('slug = "a"\nrepo_url = "x"\nstorage_size = 1')


def test_load_missing_file(tmp_path):
    with pytest.raises(CliError) as e:
        manifest.load(tmp_path / "nope.toml")
    assert e.value.code == ExitCode.USAGE


def test_plan_create():
    plan = manifest.plan(manifest.parse(FULL), None, redeploy=False)
    assert plan.action == "create"
    assert plan.redeploy is True  # the first build always happens
    assert plan.changes["branch"] == {"from": None, "to": "prod"}
    assert "slug" not in plan.changes
    assert plan.describe().startswith("app sales: create")


def test_plan_update_only_changed_fields_and_normalizes_sets():
    spec = manifest.parse(FULL)
    app = make_app(
        slug="sales",
        repo_url="https://github.com/acme/sales",
        branch="prod",
        main_file="app.py",
        public=True,
        allowed_groups=["sales"],
        tags=["team:sales"],
        hibernate_enabled=True,
        hibernate_after_seconds=3600,
        poll_enabled=True,
        poll_interval_seconds=300,
    )
    plan = manifest.plan(spec, app, redeploy=True)
    assert plan.action == "update"
    assert plan.changes == {"public": {"from": True, "to": False}}
    assert plan.redeploy and not plan.rebuild_by_patch
    assert plan.reason == "redeploy (branch prod)"
    assert "public  true -> false" in plan.describe()


def test_plan_rebuild_fields_rely_on_patch():
    spec = manifest.parse('slug = "demo"\nrepo_url = "https://github.com/x/y"\nbranch = "dev"')
    plan = manifest.plan(spec, make_app(), redeploy=False)
    assert plan.rebuild_by_patch and plan.redeploy
    assert plan.reason.startswith("rebuild")


def test_plan_noop_and_no_redeploy():
    spec = manifest.parse('slug = "demo"\nrepo_url = "https://github.com/x/y"')
    plan = manifest.plan(spec, make_app(), redeploy=False)
    assert plan.action == "none" and not plan.redeploy
    assert "settings up to date" in plan.describe()
    assert "--no-redeploy" in plan.describe()


def test_plan_skips_redeploy_while_building():
    spec = manifest.parse('slug = "demo"\nrepo_url = "https://github.com/x/y"')
    plan = manifest.plan(spec, make_app(state="building"), redeploy=True)
    assert not plan.redeploy
    assert "already in progress" in plan.reason


def test_plan_rejects_immutable_change():
    spec = manifest.parse('slug = "demo"\nrepo_url = "https://github.com/x/y"\napp_type = "static"')
    with pytest.raises(CliError) as e:
        manifest.plan(spec, make_app(), redeploy=True)
    assert e.value.code == ExitCode.USAGE
    assert "can't change after creation" in e.value.message


def test_plan_to_dict():
    spec = manifest.parse('slug = "demo"\nrepo_url = "https://github.com/x/y"\npublic = false')
    d = manifest.plan(spec, make_app(), redeploy=True).to_dict()
    assert d == {
        "action": "update",
        "slug": "demo",
        "changes": {"public": {"from": True, "to": False}},
        "redeploy": True,
        "reason": "redeploy (branch main)",
    }


def test_python_apps():
    """Python web apps (issue #361): start_command is required and belongs to
    them; a new command rebuilds, a new health path restarts."""
    base = 'slug = "demo"\nrepo_url = "https://github.com/x/y"\napp_type = "python"\n'
    command = "uvicorn main:app --host 0.0.0.0 --port $PORT"
    spec = manifest.parse(base + f'start_command = "{command}"\nhealth_path = "/healthz"\n')
    assert (spec["start_command"], spec["health_path"]) == (command, "/healthz")
    live = make_app(app_type="python", main_file=None, start_command=command,
                    health_path="/healthz")  # fmt: skip
    assert manifest.plan(spec, live, redeploy=False).action == "none"
    # the server stores the command trimmed
    padded = manifest.parse(base + f'start_command = "  {command} "\nhealth_path = "/healthz"\n')
    assert manifest.plan(padded, live, redeploy=False).action == "none"
    rebuilt = manifest.plan(spec, {**live, "start_command": "gradio app.py"}, redeploy=False)
    assert rebuilt.rebuild_by_patch and rebuilt.redeploy
    restarted = manifest.plan(spec, {**live, "health_path": "/"}, redeploy=False)
    assert not restarted.redeploy
    assert restarted.reason.endswith("; the app restarts with its new health path")
    with pytest.raises(CliError, match="python apps need a start_command"):
        manifest.parse(base)
    with pytest.raises(CliError, match="main_file does not apply to python apps"):
        manifest.parse(base + 'start_command = "x"\nmain_file = "app.py"\n')
    for key in ("start_command", "health_path"):
        with pytest.raises(CliError, match=f"{key} does not apply to streamlit apps"):
            manifest.parse(f'slug = "a"\nrepo_url = "x"\n{key} = "/x"\n')
    # python apps take a Python version and storage, like Streamlit ones
    manifest.parse(base + 'start_command = "x"\npython_version = "3.12"\nstorage_size = "1Gi"\n')


def test_a_pinned_app_is_not_redeployed_by_apply():
    """After a rollback (issue #355), a pipeline's apply leaves the app where
    it is; a settings change still rebuilds, of the pinned commit."""
    spec = {"slug": "demo", "branch": "main"}
    app = make_app(pinned_commit="ab" * 20)
    plan = manifest.plan(spec, app, redeploy=True)
    assert (plan.action, plan.redeploy) == ("none", False)
    assert (
        plan.reason
        == "no redeploy: the app is pinned to abababababab (`orbital deploy demo` unpins it)"
    )
    plan = manifest.plan({**spec, "main_file": "other.py"}, app, redeploy=True)
    assert plan.rebuild_by_patch and plan.redeploy
    assert plan.reason == "rebuild of the pinned commit abababababab (settings changed)"
    plan = manifest.plan({**spec, "branch": "release"}, app, redeploy=True)
    assert plan.reason == "rebuild (settings changed; branch release)"
    # another repository unpins it too (issue #384)
    plan = manifest.plan({**spec, "repo_url": "https://github.com/x/z"}, app, redeploy=True)
    assert plan.rebuild_by_patch and plan.reason == "rebuild (settings changed; branch main)"
    plan = manifest.plan({**spec, "storage_size": "1Gi"}, app, redeploy=True)
    assert plan.reason.endswith("unpins it); the app restarts with its new storage")
