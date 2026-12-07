"""uv run harness [--project DIR] [--catalog DIR] <command> [options] [RUN...]

Exit status: 0 done; 1 a check failed, a refusal, a failed launch, or a watched run that did not
succeed; 2 a usage error.
"""

import argparse
import sys
import urllib.error
from pathlib import Path

from harness import catalog as catalogs
from harness import launch as launches
from harness import seqerakit
from harness.catalog import CatalogTooNew
from harness.config import Catalog, ConfigError, Project, load_project, resolve
from harness.seqera import Seqera, SeqeraError


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="harness", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project", type=Path, default=Path("."), metavar="DIR",
                   help="the project repository (default: the current directory)")
    p.add_argument("--catalog", type=Path, metavar="DIR",
                   help="a local catalog checkout, in place of the one project.yml pins")
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("check", help="check runs offline, and online against the bucket and schemas")
    c.add_argument("--offline", action="store_true", help="check the files only; call nothing")
    c.add_argument("runs", nargs="*", metavar="RUN")

    c = sub.add_parser("launch", help="check, launch, watch and record runs")
    c.add_argument("--after", metavar="ID", help="wait for this Seqera run to succeed first")
    c.add_argument("--dry-run", action="store_true", help="print each launch; launch nothing")
    c.add_argument("runs", nargs="+", metavar="RUN")

    c = sub.add_parser("resume", help="relaunch an ended run of RUN, reusing its cached tasks")
    c.add_argument("--dry-run", action="store_true")
    c.add_argument("run_id", metavar="ID")
    c.add_argument("run", metavar="RUN")

    c = sub.add_parser("test", help="launch RUN's pipeline on its test profile")
    c.add_argument("--dry-run", action="store_true")
    c.add_argument("run", metavar="RUN")

    c = sub.add_parser("sync", help="record every run not ended")
    c.add_argument("--wait", action="store_true", help="repeat every ten minutes until every run has ended")

    c = sub.add_parser("refresh", help="record every run again, ended or not")
    c.add_argument("--dry-run", action="store_true", help="print how the metrics would change; write nothing")

    c = sub.add_parser("ended", help="record one run's end and metrics")
    c.add_argument("run_id", metavar="ID")

    sub.add_parser("wiki", help="write the project's Results page")

    c = sub.add_parser("seqerakit", help="write each run's SeqeraKit launch file and the files beside it")
    c.add_argument("--out", type=Path, default=Path("seqerakit"), metavar="DIR")
    c.add_argument("runs", nargs="+", metavar="RUN")

    c = sub.add_parser("catalog", help="catalog commands")
    catalog_sub = c.add_subparsers(dest="catalog_command", required=True)
    c = catalog_sub.add_parser("check", help="validate a catalog checkout")
    c.add_argument("dir", nargs="?", type=Path, metavar="DIR")
    return p


def catalog_check(directory: Path) -> int:
    try:
        catalogs.load(directory)
    except ConfigError as e:
        return launches.report(launches.CheckResult(problems=e.problems))
    print("ok")
    return 0


def load(args: argparse.Namespace) -> tuple[Project, Catalog]:
    project = load_project(args.project)
    catalog = catalogs.load(catalogs.locate(project, args.catalog))
    return project, catalog


def run(args: argparse.Namespace) -> int:
    if args.command == "catalog":
        return catalog_check(args.dir or args.catalog or Path("."))

    project, catalog = load(args)

    if args.command == "check":
        names = args.runs or list(project.runs)
        offline = launches.check(project, catalog, names)
        if args.offline or offline.problems:
            return launches.report(offline)
        seqera = Seqera(catalog.workspaces[project.workspace])
        return launches.report(launches.check(project, catalog, names, seqera))

    if args.command == "seqerakit":
        problems = resolve(project, catalog, args.runs)
        if problems:
            return launches.report(launches.CheckResult(problems=problems))
        for name in args.runs:
            for path in seqerakit.write(launches.build_launch(project, catalog, name), args.out / name):
                print(path)
        return 0

    problems = resolve(project, catalog, [args.run] if hasattr(args, "run") else getattr(args, "runs", None))
    if problems:
        return launches.report(launches.CheckResult(problems=problems))
    seqera = Seqera(catalog.workspaces[project.workspace])

    if args.command == "test":
        return launches.test(project, catalog, args.run, seqera, dry_run=args.dry_run)

    from harness.synapse import Synapse, SynapseError  # synapseclient is slow to import

    def recorder() -> Synapse | None:
        try:
            return Synapse(project, catalog, seqera)
        except Exception as e:  # noqa: BLE001 -- a launch goes ahead without Synapse
            print(f"recording in Synapse failed: cannot log in: {e}")
            return None

    if args.command == "launch":
        return launches.launch(project, catalog, args.runs, seqera,
                               None if args.dry_run else recorder(), after=args.after, dry_run=args.dry_run)
    if args.command == "resume":
        return launches.resume(project, catalog, args.run_id, args.run, seqera,
                               None if args.dry_run else recorder(), dry_run=args.dry_run)

    try:
        synapse = Synapse(project, catalog, seqera)
        if args.command == "sync":
            return synapse.sync(wait=args.wait)
        if args.command == "refresh":
            return synapse.refresh(dry_run=args.dry_run)
        if args.command == "ended":
            synapse.ended(args.run_id)
            return 0
        synapse.wiki()
        return 0
    except SynapseError as e:
        print(f"harness: {e}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return run(args)
    except ConfigError as e:
        return launches.report(launches.CheckResult(problems=e.problems))
    except (CatalogTooNew, SeqeraError) as e:
        print(f"harness: {e}", file=sys.stderr)
        return 1
    except urllib.error.URLError as e:
        print(f"harness: cannot reach Seqera: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("harness: interrupted; launched runs keep going, and `harness sync` records them later",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
