"""Command line for reproducible preparation, external decisions and replay."""
import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from . import __version__, audit, metrics, recorded, replay, validate, verify
from .exchange import emit, exchange, parse, read
from .schema import advisories, digest, require


def parser():
    p = argparse.ArgumentParser(prog="astrofollow", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    commands = p.add_subparsers(dest="command", required=True)
    generate = commands.add_parser("generate", help="create a seeded synthetic window scenario")
    generate.add_argument("--seed", type=int, default=7)
    generate.add_argument("--satellites", type=int, default=14)
    generate.add_argument("--requests", type=int, default=24)
    campaign = commands.add_parser("campaign", help="build a constellation, alerts and calendars")
    campaign.add_argument("config", type=Path)
    campaign.add_argument("--template", action="store_true",
                          help="stop before propagation and output the editable geometry input")
    benchmark = commands.add_parser("benchmark", help="verify a frozen benchmark directory")
    benchmark.add_argument("suite", type=Path)
    prepare = commands.add_parser("prepare", help="propagate orbits and prepare calendars")
    prepare.add_argument("config", type=Path)
    skymap = commands.add_parser("skymap", help="convert a local HEALPix FITS map to GW JSON")
    skymap.add_argument("fits", type=Path)
    skymap.add_argument("--map-id", required=True)
    skymap.add_argument("--release-ms", type=int, required=True)
    validate_cmd = commands.add_parser("validate", help="check an input and show its fingerprint")
    run = commands.add_parser("run", help="execute explicit decisions and audit the result")
    mode = run.add_mutually_exclusive_group(required=True)
    mode.add_argument("--replay", metavar="REPLIES.jsonl", type=Path)
    mode.add_argument("--interactive", action="store_true", help="JSON Lines via stdin/stdout")
    inspect = commands.add_parser("audit", help="reconstruct physical feasibility")
    check = commands.add_parser("verify", help="audit, then replay all decisions exactly")
    stats = commands.add_parser("metrics", help="audit and summarize a result")
    extract = commands.add_parser("extract", help="verify and export just the JSON Lines replies")
    for cmd in (validate_cmd, run, inspect, check, stats, extract):
        cmd.add_argument("scenario", type=Path)
    for cmd in (inspect, check, stats, extract):
        cmd.add_argument("result", type=Path)
    for cmd in (generate, campaign, benchmark, prepare, skymap, validate_cmd, run, inspect, check,
                stats, extract):
        cmd.add_argument("-o", "--output", type=Path, help="write a UTF-8 file instead of stdout")
    return p


def execute(args):
    if args.command == "campaign":
        from .campaign import build_campaign, campaign_template
        build = campaign_template if args.template else build_campaign
        return build(read(args.config))
    if args.command == "benchmark":
        from .benchmark import check_suite
        return check_suite(args.suite)
    if args.command == "generate":
        from .synthetic import generate
        return generate(args.seed, args.satellites, args.requests)
    if args.command == "prepare":
        from .geometry import prepare
        return prepare(read(args.config))
    if args.command == "skymap":
        from .extensions.skymap import read_skymap
        return read_skymap(args.fits, args.map_id, args.release_ms)
    scene = read(args.scenario)
    if args.command == "validate":
        validate(scene)
        return dict(ok=True, run_id=scene["run_id"], scenario_sha256=digest(scene),
                    warnings=advisories(scene), version=__version__,
                    satellites=len(scene["satellites"]), requests=len(scene["requests"]))
    if args.command == "run":
        if args.interactive:
            result = exchange(scene, sys.stdin, sys.stdout)
        else:
            with args.replay.open(encoding="utf-8-sig") as source:
                result = replay(scene, (parse(line) for line in source))
        audit(scene, result)
        return result
    result = read(args.result)
    if args.command == "verify":
        return verify(scene, result)
    if args.command == "audit":
        return audit(scene, result)
    if args.command == "extract":
        verify(scene, result)
        return recorded(result)
    audit(scene, result)
    return metrics(scene, result)


def _save(obj, stream, lines=False):
    if lines:
        for reply in obj:
            emit(reply, stream)
    else:
        json.dump(obj, stream, indent=2, allow_nan=False)
        stream.write("\n")


def main(argv=None):
    args = parser().parse_args(argv)
    temp = None
    live = getattr(args, "interactive", False)
    try:
        out = args.output
        if out:
            if args.command == "benchmark":
                require(not out.resolve().is_relative_to(args.suite.resolve()),
                        "write the benchmark report outside the benchmark directory")
            for key in ("scenario", "config", "replay", "result", "fits"):
                path = getattr(args, key, None)
                require(path is None or path.resolve() != out.resolve(), "output is also an input")
        data = execute(args)
        if out:
            out.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=out.parent,
                                    delete=False, newline="\n") as stream:
                temp = Path(stream.name)
                _save(data, stream, args.command == "extract")
            os.replace(temp, out)
            temp = None
        elif not live:
            _save(data, sys.stdout, args.command == "extract")
        if live:
            emit({"type": "result", "result": data}, sys.stdout)
    except (ValueError, TypeError, OSError, RecursionError, OverflowError) as exc:
        print(f"AstroFollow: {exc}", file=sys.stderr)
        return 1
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
