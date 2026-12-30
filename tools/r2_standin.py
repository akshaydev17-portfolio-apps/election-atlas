"""A stand-in for R2's S3 API, for tests: buckets in memory behind a local server.

    with R2StandIn(buckets=['a-bucket'], allowed=['a-bucket']) as r2:
        bucket = r2s3.R2Bucket(r2.endpoint, 'a-bucket', r2.key_id, r2.secret)

It answers as R2's S3 API is documented to (Cloudflare, "S3 API compatibility"
and "Authentication", read 2026-12-30), for the two requests the Harvesters
make and for the ways they can be turned away:

  * every request must be signed, by AWS Signature Version 4, with the one key
    the stand-in knows, over the headers it names, and its x-amz-content-sha256
    must be the hash of its body. The stand-in works the signature out again
    from the request it received. Anything else is 403 SignatureDoesNotMatch;
  * the key is an "Object Read & Write" token limited to the buckets in
    `allowed`: any other bucket, there or not, is 403 AccessDenied;
  * GET of a key the bucket does not hold is 404 NoSuchKey;
  * PUT with `If-None-Match: *` to a key the bucket holds is 412
    PreconditionFailed and writes nothing.

`fail` makes it misbehave: a function given (method, bucket, key, how many times
this request has been asked) that returns a status to answer with, or 'lost' to
do what was asked and then answer 500 (a write whose answer never arrived), or
'cut' to do what was asked and send half an answer, or 'cut refusal' to do
nothing and send half of a 403, or
an address to redirect to (302), or None to answer properly.

What it is not: R2. That a real bucket-scoped token is accepted, and what R2
answers a token asked about another bucket, only a run against Cloudflare shows.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harvest import r2s3  # noqa: E402
from standin import CUT_SHORT, StandIn  # noqa: E402

KEY_ID = 'standin-access-key-id'
SECRET = 'standin-secret-access-key-never-sent'


def xml(status, code, message):
    return status, {'content-type': 'application/xml'}, f'<?xml version="1.0" encoding="UTF-8"?><Error><Code>{code}</Code><Message>{message}</Message></Error>'.encode()


class R2StandIn(StandIn):
    def __init__(self, buckets, allowed, fail=None):
        super().__init__(self.respond)
        self.objects = {name: {} for name in buckets}
        self.content_types = {}
        self.allowed, self.fail = set(allowed), fail
        self.key_id, self.secret = KEY_ID, SECRET
        self.asked = {}

    @property
    def endpoint(self):
        return self.url('').rstrip('/')

    def signed_properly(self, request):
        given = request.headers.get('authorization', '')
        try:
            names = given.split('SignedHeaders=')[1].split(',')[0].split(';')
        except IndexError:
            return False
        if not {'host', 'x-amz-date', 'x-amz-content-sha256'} <= set(names) or any(name not in request.headers for name in names):
            return False
        if request.headers['x-amz-content-sha256'] != r2s3.sha256_hex(request.body):
            return False
        want = r2s3.signature(request.method, request.path, {name: request.headers[name] for name in names},
                              request.headers['x-amz-content-sha256'], self.key_id, self.secret)
        return given == want

    def respond(self, request):
        if not self.signed_properly(request):
            return xml(403, 'SignatureDoesNotMatch', 'The request signature we calculated does not match the signature you provided.')
        bucket, _, key = request.path.lstrip('/').partition('/')
        if bucket not in self.allowed:
            return xml(403, 'AccessDenied', 'Access Denied')
        if bucket not in self.objects:
            return xml(404, 'NoSuchBucket', 'The specified bucket does not exist.')
        count = self.asked[(request.method, bucket, key)] = self.asked.get((request.method, bucket, key), 0) + 1
        how = self.fail(request.method, bucket, key, count) if self.fail else None
        if isinstance(how, str) and how.startswith('http'):
            return 302, {'Location': how}, b''
        if isinstance(how, int):
            return xml(how, 'InternalError' if how >= 500 else 'AccessDenied', 'the stand-in was told to answer this')
        if how == 'cut refusal':
            return 403, {'content-type': 'application/xml'}, CUT_SHORT
        held = self.objects[bucket]
        if request.method == 'GET':
            if key not in held:
                return xml(404, 'NoSuchKey', 'The specified key does not exist.')
            return 200, {'content-type': self.content_types.get((bucket, key), 'application/octet-stream')}, CUT_SHORT if how == 'cut' else held[key]
        if request.method == 'PUT':
            if request.headers.get('if-none-match') == '*' and key in held:
                return xml(412, 'PreconditionFailed', 'At least one of the pre-conditions you specified did not hold.')
            held[key] = request.body
            self.content_types[(bucket, key)] = request.headers.get('content-type')
            if how == 'lost':
                return xml(500, 'InternalError', 'the stand-in wrote this and was told to say it failed')
            return 200, {}, CUT_SHORT if how == 'cut' else b''
        return xml(405, 'MethodNotAllowed', 'The specified method is not allowed against this resource.')
