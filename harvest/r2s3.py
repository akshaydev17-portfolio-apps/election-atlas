"""One R2 bucket through R2's S3 API, each request signed with AWS Signature Version 4.

The scheduled Harvesters publish with a credential that can read and write the
objects of ONE bucket and do nothing else: an R2 API token with the permission
"Object Read & Write", limited to that bucket. Cloudflare's documentation (R2,
"Authentication", https://developers.cloudflare.com/r2/api/tokens/, read
2026-12-30) says of it: "The Object Read & Write and Object Read only
permissions are only supported by the S3-compatible API", and not by the
Cloudflare REST API. wrangler talks to the REST API, so such a token cannot be
used through wrangler; this is why the publish does not use wrangler.

What Cloudflare documents, and this file relies on (R2, "S3 API compatibility",
https://developers.cloudflare.com/r2/api/s3/api/, read the same day):

  * the endpoint is https://<ACCOUNT_ID>.r2.cloudflarestorage.com, and "the
    region for an R2 bucket is `auto`";
  * the token's Access Key ID and Secret Access Key are what an S3 client signs
    with;
  * GetObject and PutObject are implemented, and PutObject honours If-None-Match,
    "evaluated atomically": with `If-None-Match: *` a name the bucket already
    holds is not written over, whatever this code believed a moment before.

The bucket is addressed by path (https://<endpoint>/<bucket>/<key>), as
Cloudflare's own AWS CLI example does.

Three requests only: GET an object, PUT an object, and nothing is ever deleted
or listed. An answer that is not a plain yes is never taken for one: a missing
object is 404 with the code NoSuchKey and only that; a refusal (403 and the
like) and a failure (no answer, one that is malformed or cut short, 5xx) raise
S3Error, the second after two more tries. A redirect is not followed: a signed
request goes to the endpoint it was signed for and nowhere else. The secret is
used to sign and is never sent, printed or put in an error. Standard library
only.
"""
import datetime as dt
import hashlib
import hmac
import http.client
import re
import time
import urllib.error
import urllib.parse
import urllib.request

REGION = 'auto'
SERVICE = 's3'
ACCOUNT = re.compile(r'^[0-9a-f]{32}$')
BUCKET = re.compile(r'^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$')
KEY = re.compile(r'^[A-Za-z0-9._/-]+$')          # the keys this job writes; none needs escaping in a URL
TRIES = 3                                         # for an answer that says nothing of the object: no answer, 429, 5xx
WAITS = (2, 5)
TIMEOUT = 60
ANSWER_LIMIT = 16 * 1024 * 1024
CLIENT = 'election-atlas-harvester/1'


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_OPEN = urllib.request.build_opener(_NoRedirect).open


class S3Error(Exception):
    """The bucket did not do what was asked. `status` is the HTTP status, None when there was no answer;
    `code` is the S3 error code of the answer, when it gave one."""

    def __init__(self, message, status=None, code=None):
        super().__init__(message)
        self.status, self.code = status, code

    @property
    def refused(self):
        """The bucket answered, and the answer was no: the request did not take effect."""
        return self.status is not None and 400 <= self.status < 500 and self.status not in (408, 429)


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def _read(response, limit):
    """Up to `limit` bytes of an answer's body. Raises IncompleteRead when it ends before the length it promised."""
    data = response.read(limit)
    promised = response.headers.get('Content-Length', '')
    if promised.isdigit() and len(data) < min(int(promised), limit):
        raise http.client.IncompleteRead(data, int(promised) - len(data))
    return data


def _hmac(key, text):
    return hmac.new(key, text.encode('utf-8'), hashlib.sha256).digest()


def signature(method, path, headers, payload_hash, key_id, secret, region=REGION, service=SERVICE):
    """The Authorization header for one request with no query string, by AWS Signature Version 4.

    `path` is the request's path as sent. `headers` are the headers that are signed, {name: value}: they
    must include host and x-amz-date, and every one of them must be sent as given.
    """
    signed = {name.lower(): ' '.join(str(value).split()) for name, value in headers.items()}
    names = ';'.join(sorted(signed))
    canonical = '\n'.join([method, path, '', *[f'{name}:{signed[name]}' for name in sorted(signed)], '', names, payload_hash])
    stamp = signed['x-amz-date']
    scope = f'{stamp[:8]}/{region}/{service}/aws4_request'
    to_sign = '\n'.join(['AWS4-HMAC-SHA256', stamp, scope, sha256_hex(canonical.encode('utf-8'))])
    key = _hmac(_hmac(_hmac(_hmac(('AWS4' + secret).encode('utf-8'), stamp[:8]), region), service), 'aws4_request')
    return f'AWS4-HMAC-SHA256 Credential={key_id}/{scope},SignedHeaders={names},Signature={hmac.new(key, to_sign.encode("utf-8"), hashlib.sha256).hexdigest()}'


def endpoint_of(account):
    if not ACCOUNT.match(account or ''):
        raise ValueError('the Cloudflare account id is not 32 hex digits')
    return f'https://{account}.r2.cloudflarestorage.com'


class R2Bucket:
    """One bucket. `endpoint` is https://<ACCOUNT_ID>.r2.cloudflarestorage.com (endpoint_of)."""

    def __init__(self, endpoint, name, key_id, secret, opener=_OPEN, now=None, sleep=time.sleep):
        if not BUCKET.match(name or ''):
            raise ValueError(f'{name!r} is not a bucket name')
        if not key_id or not secret:
            raise ValueError('no access key to sign with')
        self.name, self._endpoint, self._key_id, self._secret = name, endpoint.rstrip('/'), key_id, secret
        self._open, self._sleep = opener, sleep
        self._now = now or (lambda: dt.datetime.now(dt.timezone.utc))

    def _once(self, method, key, body, extra):
        if not KEY.match(key) or any(part in ('', '.', '..') for part in key.split('/')):
            raise ValueError(f'{key!r} is not a key this job writes')
        url = f'{self._endpoint}/{self.name}/{key}'
        parts = urllib.parse.urlsplit(url)
        payload = sha256_hex(body)
        headers = {'host': parts.netloc, 'x-amz-content-sha256': payload, 'x-amz-date': self._now().strftime('%Y%m%dT%H%M%SZ'), **extra}
        request = urllib.request.Request(url, method=method, data=body if method == 'PUT' else None)
        for name, value in headers.items():
            if name != 'host':
                request.add_header(name, value)
        request.add_header('Authorization', signature(method, parts.path, headers, payload, self._key_id, self._secret))
        request.add_header('User-Agent', CLIENT)
        try:
            try:
                with self._open(request, timeout=TIMEOUT) as response:
                    return _read(response, ANSWER_LIMIT + 1)
            except urllib.error.HTTPError as error:
                with error:
                    said = _read(error, 4096).decode('utf-8', 'replace')
                code = re.search(r'<Code>([^<]{1,80})</Code>', said)
                message = re.search(r'<Message>([^<]{1,300})</Message>', said)
                raise S3Error(f'{method} {key}: status {error.code}' + (f' {code.group(1)}' if code else '') + (f' ({message.group(1)})' if message else ''),
                              error.code, code.group(1) if code else None) from None
        except (OSError, ValueError, http.client.HTTPException) as error:
            raise S3Error(f'{method} {key}: no answer ({type(error).__name__})') from None

    def _ask(self, method, key, body=b'', extra=None):
        for attempt in range(TRIES):
            try:
                return self._once(method, key, body, extra or {})
            except S3Error as error:
                if error.refused or attempt == TRIES - 1:
                    raise
                self._sleep(WAITS[attempt])
        raise AssertionError('unreachable')

    def get(self, key):
        """The object's bytes; None when the bucket holds no such object, and only then."""
        try:
            found = self._ask('GET', key)
        except S3Error as error:
            if error.status == 404 and error.code == 'NoSuchKey':
                return None
            raise
        if len(found) > ANSWER_LIMIT:
            raise S3Error(f'GET {key}: the object is larger than anything this job writes')
        return found

    def put(self, key, data, only_if_absent=False):
        """Write `data` at `key` as JSON. `only_if_absent`: the bucket itself refuses (412) a key it already holds."""
        extra = {'content-type': 'application/json'}
        if only_if_absent:
            extra['if-none-match'] = '*'
        self._ask('PUT', key, data, extra)
