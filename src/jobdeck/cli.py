import argparse
import sys
from pathlib import Path

from jobdeck import __version__, profile
from jobdeck.ui.modes import MODES, watch


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="jobdeck", description="Watch long-running jobs in the terminal."
    )
    parser.add_argument("--version", action="version", version=f"jobdeck {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    watching = commands.add_parser("watch", help="show the jobs of a folder")
    watching.add_argument("directory", nargs="?", type=Path, default=Path("logs"))
    watching.add_argument("--console", choices=MODES, default="auto")
    watching.add_argument("--refresh-hz", type=float, default=4.0)
    watching.add_argument("--sample-s", type=float, default=1.0)
    watching.add_argument(
        "--profile", help="module:attribute of a jobdeck.Profile for your project"
    )
    demo = commands.add_parser("demo", help="run a simulated training job")
    demo.add_argument("directory", nargs="?", type=Path, default=Path("jobdeck-demo"))
    demo.add_argument("--epochs", type=int, default=30)
    demo.add_argument("--speed", type=float, default=1.0)
    args = parser.parse_args(argv)
    if args.command == "demo":
        from jobdeck.demo import run

        run(args.directory, args.epochs, args.speed)
        return 0
    try:
        profile.use(profile.load(args.profile))
    except (ImportError, AttributeError, TypeError) as error:
        print(f"jobdeck: cannot load the profile: {error}", file=sys.stderr)
        return 2
    watch(args.directory, args.console, args.refresh_hz, args.sample_s)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
