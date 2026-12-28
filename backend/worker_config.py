#!/usr/bin/env python3
"""The names one environment of the Worker config uses, for the workflows.

    python3 backend/worker_config.py preprod >> "$GITHUB_ENV"

Prints, for `production` (the top level of backend/wrangler.jsonc) or `preprod`
(its env.preprod), one NAME=value line each:

    WORKER        the Worker wrangler deploys                election-atlas-preprod
    D1_DATABASE   the database bound as DB                   election-atlas-preprod
    R2_BUCKET     the bucket bound as DOCS                   election-atlas-docs-preprod
    WRANGLER_ENV  what selects the environment in wrangler   --env preprod   (empty for production)

The workflows take every database and bucket name from here, so a step cannot
name one environment's resource while it runs against the other: wrangler looks a
database up by name in the account when the selected environment does not bind
that name, so a wrong name would not fail, it would reach the other database.
What the names may be is not decided here. `portfolio-app check-env`, which every
workflow runs first, refuses a config whose pre-prod names are not the live ones
plus "-preprod".
"""
import json
import re
import sys
from pathlib import Path

CONFIG = Path(__file__).resolve().parent / 'wrangler.jsonc'
ENVIRONMENTS = ('preprod', 'production')


def strip_jsonc(text):
    """Drop // and /* */ comments outside strings, and trailing commas."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == '\\' else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith('//', i):
            i = text.find('\n', i) if '\n' in text[i:] else n
        elif text.startswith('/*', i):
            i = text.index('*/', i) + 2
        else:
            out.append(c)
            i += 1
    return re.sub(r',(\s*[}\]])', r'\1', ''.join(out))


def _one(entries, binding, field, where):
    found = [e[field] for e in entries or [] if e.get('binding') == binding and e.get(field)]
    if len(found) != 1:
        raise ValueError(f'{where} binds {binding} {len(found)} times; expected once, with a {field}')
    return found[0]


def names(config, environment):
    """{WORKER, D1_DATABASE, R2_BUCKET, WRANGLER_ENV} for `environment`. Raises ValueError."""
    if environment not in ENVIRONMENTS:
        raise ValueError(f'the environment is {" or ".join(ENVIRONMENTS)}, not "{environment}"')
    if environment == 'production':
        part, where, worker, flag = config, 'the top level', config['name'], ''
    else:
        part = (config.get('env') or {}).get(environment)
        if not isinstance(part, dict):
            raise ValueError(f'the config has no env.{environment}')
        # wrangler appends the environment's name to the top-level one
        where, worker, flag = f'env.{environment}', f'{config["name"]}-{environment}', f'--env {environment}'
    return {
        'WORKER': worker,
        'D1_DATABASE': _one(part.get('d1_databases'), 'DB', 'database_name', where),
        'R2_BUCKET': _one(part.get('r2_buckets'), 'DOCS', 'bucket_name', where),
        'WRANGLER_ENV': flag,
    }


def main(argv):
    if len(argv) != 2:
        print(f'usage: {argv[0]} <{"|".join(ENVIRONMENTS)}>', file=sys.stderr)
        return 2
    try:
        found = names(json.loads(strip_jsonc(CONFIG.read_text(encoding='utf-8'))), argv[1])
    except ValueError as e:
        print(f'{CONFIG.name}: {e}', file=sys.stderr)
        return 1
    for key, value in found.items():
        print(f'{key}={value}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
