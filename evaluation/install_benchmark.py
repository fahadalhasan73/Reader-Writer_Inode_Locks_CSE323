#!/usr/bin/env python3
"""Run from the xv6 directory; installs user/rwbench.c and edits Makefile UPROGS."""
from pathlib import Path
import re
import shutil

root = Path.cwd()
source = Path(__file__).resolve().parent / 'rwbench.c'
makefile = root / 'Makefile'
if not (root / 'user' / 'user.h').exists() or not makefile.exists():
    raise SystemExit('ERROR: Run this from the xv6 directory (containing Makefile and user/user.h).')
shutil.copyfile(source, root / 'user' / 'rwbench.c')
s = makefile.read_text()
if '$U/_rwbench' not in s:
    lines = s.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines)
                  if re.match(r'^UPROGS\s*=', line)), None)
    if start is None:
        raise SystemExit('ERROR: Cannot locate UPROGS. Add $U/_rwbench manually to Makefile.')
    end = start
    while lines[end].rstrip().endswith('\\'):
        end += 1
        if end >= len(lines):
            raise SystemExit('ERROR: Unterminated UPROGS list.')
    # The last existing entry becomes a continuation line.
    lines[end] = lines[end].rstrip('\n') + ' \\\n'
    lines.insert(end + 1, '\t$U/_rwbench\n')
    makefile.write_text(''.join(lines))
print('Installed user/rwbench.c and added $U/_rwbench to Makefile.')
print('Review with: git diff -- Makefile user/rwbench.c')
