"""Print `export KEY='value'` lines for a dotenv file, safely shell-quoted.

Used by scripts/dev.sh and `make migrate` so values with spaces, $, &, ! or quotes
(for example database passwords) are passed through unchanged.
"""

import re
import shlex
import sys
from pathlib import Path

from dotenv import dotenv_values

KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def main(path: str) -> None:
    if not Path(path).is_file():
        return
    for key, value in dotenv_values(path, interpolate=False).items():
        if KEY.match(key) and value is not None:
            print(f"export {key}={shlex.quote(value)}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".env")
