"""Build and preview the versioned project documentation."""

import argparse
import subprocess

from tools import PROJECT_ROOT, project_config


def documentation_version():
    """Return the major.minor series used for versioned documentation."""
    parts = project_config()["project"]["version"].split(".")
    if len(parts) < 2:
        raise ValueError("Project version must contain major and minor parts")
    return f"{parts[0]}.{parts[1]}.x"


def documentation_command(command):
    if command == "dev":
        return ("mkdocs", "serve")
    if command not in ("build", "deploy"):
        raise KeyError(command)
    # mike skips the push on unchanged content without --allow-empty.
    publish = ("--push", "--allow-empty", "--remote", "omoolab") if command == "deploy" else ()
    return ("mike", "deploy", "--update-aliases", *publish, documentation_version(), "latest")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build or preview the documentation.")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("build", help="Build the current major.minor documentation locally")
    commands.add_parser("dev", help="Serve the current documentation with hot reload")
    commands.add_parser("deploy", help="Publish the current major.minor documentation and update latest")
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return
    command = documentation_command(args.command)
    print("+", subprocess.list2cmdline(command), flush=True)
    try:
        subprocess.run(command, cwd=PROJECT_ROOT, check=True)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
