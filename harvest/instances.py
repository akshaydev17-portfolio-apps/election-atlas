"""The instances of the scheduled Harvesters, and the one bucket each may write.

An instance is one deployment of the job for one environment of the atlas. There
is one: `preprod`. The live site has none, and until it is added here (on the
owner's word, docs/adr/0010) nothing in harvest/ can be pointed at its bucket.

The bucket is written down here, by name, and not only taken from whoever runs
the job. harvest/publish.py refuses to start unless all of these agree:

  * the instance it is told is one of INSTANCES;
  * the bucket it is told is that instance's bucket, letter for letter;
  * the Worker config (backend/wrangler.jsonc) binds that same bucket as DOCS in
    that instance's environment, so what is published is what that
    environment's pages read;
  * the Worker config's live environment binds another bucket.

This is the second lock. The first is the key: the job's credential is an R2
token limited to this one bucket (docs/adr/0010, "The credential"). Standard
library only.
"""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'backend'))
import worker_config  # noqa: E402

# instance -> what it is called in words, the GitHub environment its secrets are kept in, and the one bucket it writes
INSTANCES = {
    'preprod': {'label': 'pre-prod', 'environment': 'preprod', 'bucket': 'election-atlas-docs-preprod'},
}
LIVE = 'production'     # worker_config's name for the live environment: the one no instance here may write


class Refused(Exception):
    """The target is not the instance's own. Nothing was read or written."""


def target(instance, bucket, config=None):
    """The bucket `instance` may write, when `bucket` is that bucket and the Worker config agrees. Raises Refused."""
    if instance not in INSTANCES:
        raise Refused(f'there is no instance called {instance!r}: the instances are {", ".join(sorted(INSTANCES))}')
    own = INSTANCES[instance]['bucket']
    if bucket != own:
        raise Refused(f'the bucket given is {bucket!r}; the {instance} instance writes {own!r} and nothing else')
    try:
        if config is None:
            config = json.loads(worker_config.strip_jsonc(worker_config.CONFIG.read_text(encoding='utf-8')))
        bound = worker_config.names(config, INSTANCES[instance]['environment'])['R2_BUCKET']
        live = worker_config.names(config, LIVE)['R2_BUCKET']
    except (OSError, ValueError, KeyError) as error:
        raise Refused(f'the Worker config could not be read for its buckets ({error})') from error
    if bound != own:
        raise Refused(f'the Worker config binds {bound!r} in {INSTANCES[instance]["environment"]}; the {instance} instance writes {own!r}')
    if live == own:
        raise Refused(f'the Worker config binds {own!r} in the live environment too: the {instance} instance must not write what the live site reads')
    return own
