import tomllib

from tests.support.paths import PROJECT_ROOT
from tools.docs import documentation_command, documentation_version


def test_documentation_version_omits_patch():
    with (PROJECT_ROOT / "pyproject.toml").open("rb") as file:
        version = tomllib.load(file)["project"]["version"]
    assert documentation_version() == ".".join(version.split(".")[:2]) + ".x"


def test_documentation_commands():
    release = (documentation_version(), "latest")
    mike = ("mike", "deploy", "--update-aliases")
    assert documentation_command("dev") == ("mkdocs", "serve")
    assert documentation_command("build") == (*mike, *release)
    assert documentation_command("deploy") == (*mike, "--push", "--allow-empty", "--remote", "omoolab", *release)
