"""Export the OpenAPI spec without running the server.

    mockpay-openapi                     # writes ./openapi.json
    mockpay-openapi -o docs/api.json
    mockpay-openapi -o -                # print to stdout
    mockpay-openapi --check             # exit 1 if ./openapi.json is stale (for CI)
    python -m app.openapi_export ...    # same, without installing the script
"""

import argparse
import json
import sys
from pathlib import Path


def render() -> str:
    from app.main import app

    return json.dumps(app.openapi(), indent=2, sort_keys=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mockpay-openapi", description=__doc__.splitlines()[0])
    parser.add_argument("-o", "--output", default="openapi.json", help="output path, or '-' for stdout")
    parser.add_argument("--check", action="store_true", help="fail if the output file is missing or out of date")
    args = parser.parse_args(argv)

    spec = render()
    if args.output == "-":
        sys.stdout.write(spec)
        return 0

    out = Path(args.output)
    if args.check:
        if not out.exists() or out.read_text() != spec:
            print(f"{out} is out of date; run `mockpay-openapi -o {out}`", file=sys.stderr)
            return 1
        print(f"{out} is up to date")
        return 0

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(spec)
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
