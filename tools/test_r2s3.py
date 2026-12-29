"""harvest/r2s3.py signs as AWS Signature Version 4 says, and takes no answer for a yes that is not one.

    python3 -m unittest discover -s tools -p 'test_*.py'

The signing is checked against the two worked examples of AWS's own
documentation ("Authenticating Requests: Using the Authorization Header (AWS
Signature Version 4)", the examples "GET Object" and "PUT Object": its example
key, its requests, its signatures). Everything else talks to
tools/r2_standin.py, a stand-in for R2's S3 API on this machine that works each
request's signature out again and turns away what R2 is documented to turn away.
Nothing is sent to Cloudflare.

What they cannot show: that Cloudflare accepts a real token limited to one
bucket for these requests. The job's first step on a runner shows that
(`harvest/publish.py --check`), before sansad.in is asked anything.
"""
import datetime as dt
import http.client
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))
from harvest import r2s3  # noqa: E402
from r2_standin import KEY_ID, SECRET, R2StandIn  # noqa: E402
from standin import StandIn, closed_port  # noqa: E402

OWN, OTHER = 'a-bucket-preprod', 'a-bucket'
AWS_KEY, AWS_SECRET = 'AKIAIOSFODNN7EXAMPLE', 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY'
EMPTY = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'


class TheSignature(unittest.TestCase):
    def test_aws_get_object_example(self):
        got = r2s3.signature('GET', '/test.txt', {'Host': 'examplebucket.s3.amazonaws.com', 'Range': 'bytes=0-9', 'x-amz-content-sha256': EMPTY,
                                                  'x-amz-date': '20130524T000000Z'}, EMPTY, AWS_KEY, AWS_SECRET, region='us-east-1')
        self.assertEqual(got, 'AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request,'
                              'SignedHeaders=host;range;x-amz-content-sha256;x-amz-date,'
                              'Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41')

    def test_aws_put_object_example(self):
        body = b'Welcome to Amazon S3.'
        self.assertEqual(r2s3.sha256_hex(body), '44ce7dd67c959e0d3524ffac1771dfbba87d2b6b4b4e99e42034a8b803f8b072')
        got = r2s3.signature('PUT', '/test%24file.text', {
            'Host': 'examplebucket.s3.amazonaws.com', 'Date': 'Fri, 24 May 2013 00:00:00 GMT', 'x-amz-date': '20130524T000000Z',
            'x-amz-storage-class': 'REDUCED_REDUNDANCY', 'x-amz-content-sha256': r2s3.sha256_hex(body)},
            r2s3.sha256_hex(body), AWS_KEY, AWS_SECRET, region='us-east-1')
        self.assertTrue(got.endswith('SignedHeaders=date;host;x-amz-content-sha256;x-amz-date;x-amz-storage-class,'
                                     'Signature=98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd'), got)

    def test_r2s_region_is_auto_and_its_endpoint_is_the_accounts(self):
        got = r2s3.signature('GET', '/b/k', {'host': 'h', 'x-amz-date': '20261230T211700Z', 'x-amz-content-sha256': EMPTY}, EMPTY, 'id', 'secret')
        self.assertIn('Credential=id/20261230/auto/s3/aws4_request,', got)
        self.assertEqual(r2s3.endpoint_of('0123456789abcdef0123456789abcdef'), 'https://0123456789abcdef0123456789abcdef.r2.cloudflarestorage.com')
        for wrong in ('', None, 'not-an-account', '0123456789ABCDEF0123456789ABCDEF', '0123456789abcdef0123456789abcdef.evil.example'):
            with self.assertRaises(ValueError):
                r2s3.endpoint_of(wrong)


class Served(unittest.TestCase):
    def serve(self, fail=None, secret=SECRET):
        r2 = R2StandIn(buckets=[OWN, OTHER], allowed=[OWN], fail=fail)
        r2.__enter__()
        self.addCleanup(r2.__exit__, None, None, None)
        self.sleeps = []
        self.r2 = r2
        return r2, r2s3.R2Bucket(r2.endpoint, OWN, KEY_ID, secret, sleep=self.sleeps.append,
                                 now=lambda: dt.datetime(2026, 12, 30, 21, 17, 0, tzinfo=dt.timezone.utc))


class ReadsAndWrites(Served):
    def test_what_is_written_is_what_is_read_and_it_is_stored_as_json(self):
        r2, bucket = self.serve()
        bucket.put('data/mp/v1/roster.0123456789ab.json', b'{"a":1}\n')
        self.assertEqual(r2.objects[OWN], {'data/mp/v1/roster.0123456789ab.json': b'{"a":1}\n'})
        self.assertEqual(r2.content_types[(OWN, 'data/mp/v1/roster.0123456789ab.json')], 'application/json')
        self.assertEqual(bucket.get('data/mp/v1/roster.0123456789ab.json'), b'{"a":1}\n')
        self.assertEqual([(request.method, request.path) for request in r2.requests],
                         [('PUT', f'/{OWN}/data/mp/v1/roster.0123456789ab.json'), ('GET', f'/{OWN}/data/mp/v1/roster.0123456789ab.json')])

    def test_every_request_is_signed_for_its_own_body_and_the_secret_is_never_sent(self):
        r2, bucket = self.serve()
        bucket.put('k.json', b'{"b":2}')
        bucket.get('k.json')
        for request in r2.requests:
            self.assertTrue(r2.signed_properly(request))
            self.assertEqual(request.headers['x-amz-date'], '20261230T211700Z')
            self.assertEqual(request.headers['x-amz-content-sha256'], r2s3.sha256_hex(request.body))
            self.assertIn(f'Credential={KEY_ID}/20261230/auto/s3/aws4_request', request.headers['authorization'])
            self.assertNotIn(SECRET, request.path + repr(request.headers) + request.body.decode())

    def test_an_object_the_bucket_does_not_hold_is_none_and_nothing_else_is(self):
        r2, bucket = self.serve()
        self.assertIsNone(bucket.get('data/mp/v1/manifest.json'))
        self.assertEqual(len(r2.requests), 1, 'a plain no is not asked again')

    def test_a_write_that_must_not_replace_is_refused_by_the_bucket_itself(self):
        r2, bucket = self.serve()
        bucket.put('k.json', b'first', only_if_absent=True)
        with self.assertRaises(r2s3.S3Error) as raised:
            bucket.put('k.json', b'second', only_if_absent=True)
        self.assertEqual((raised.exception.status, raised.exception.code, raised.exception.refused), (412, 'PreconditionFailed', True))
        self.assertEqual(r2.objects[OWN]['k.json'], b'first')
        bucket.put('k.json', b'third')                      # the manifest's name, which is written over
        self.assertEqual(r2.objects[OWN]['k.json'], b'third')


class WhatIsNotAYes(Served):
    def test_a_key_limited_to_one_bucket_is_refused_another_and_that_is_never_an_empty_bucket(self):
        r2, _ = self.serve()
        other = r2s3.R2Bucket(r2.endpoint, OTHER, KEY_ID, SECRET, sleep=self.sleeps.append)
        for ask in (lambda: other.get('data/mp/v1/manifest.json'), lambda: other.put('data/mp/v1/manifest.json', b'{}')):
            with self.assertRaises(r2s3.S3Error) as raised:
                ask()
            self.assertEqual((raised.exception.status, raised.exception.code, raised.exception.refused), (403, 'AccessDenied', True))
        self.assertEqual(r2.objects[OTHER], {})
        self.assertEqual((len(r2.requests), self.sleeps), (2, []), 'a refusal is not asked again')

    def test_a_wrong_secret_is_refused_and_the_error_does_not_hold_it(self):
        r2, bucket = self.serve(secret='another-secret')
        with self.assertRaises(r2s3.S3Error) as raised:
            bucket.get('k.json')
        self.assertEqual((raised.exception.status, raised.exception.code), (403, 'SignatureDoesNotMatch'))
        self.assertNotIn('another-secret', str(raised.exception))

    def test_a_404_that_is_not_a_missing_object_stops_it(self):
        r2 = R2StandIn(buckets=[], allowed=[OWN])
        with r2:
            bucket = r2s3.R2Bucket(r2.endpoint, OWN, KEY_ID, SECRET)
            with self.assertRaises(r2s3.S3Error) as raised:
                bucket.get('data/mp/v1/manifest.json')
        self.assertEqual((raised.exception.status, raised.exception.code), (404, 'NoSuchBucket'))

    def test_a_failure_is_asked_again_twice_and_then_stops_it(self):
        r2, bucket = self.serve(fail=lambda method, name, key, count: 500 if count == 1 else None)
        r2.objects[OWN]['k.json'] = b'there'
        self.assertEqual(bucket.get('k.json'), b'there')
        self.assertEqual((len(r2.requests), self.sleeps), (2, [2]))
        r2, bucket = self.serve(fail=lambda method, name, key, count: 503)
        with self.assertRaises(r2s3.S3Error) as raised:
            bucket.get('k.json')
        self.assertEqual((raised.exception.status, raised.exception.refused, len(r2.requests), self.sleeps), (503, False, 3, [2, 5]))

    def test_a_write_whose_answer_was_lost_is_found_already_there_when_it_is_sent_again(self):
        r2, bucket = self.serve(fail=lambda method, name, key, count: 'lost' if (method, count) == ('PUT', 1) else None)
        with self.assertRaises(r2s3.S3Error) as raised:
            bucket.put('k.json', b'once', only_if_absent=True)
        self.assertEqual(raised.exception.status, 412, 'the second try finds the first one\'s object: the caller reads it back to tell')
        self.assertEqual(r2.objects[OWN]['k.json'], b'once')

    def test_an_answer_cut_short_is_no_answer_and_is_asked_again(self):
        for how in ('cut', 'cut refusal'):
            with self.subTest(how=how, then='a whole answer'):
                r2, bucket = self.serve(fail=lambda method, name, key, count: how if count == 1 else None)
                r2.objects[OWN]['k.json'] = b'there'
                self.assertEqual(bucket.get('k.json'), b'there')
                self.assertEqual((len(r2.requests), self.sleeps), (2, [2]))
            for ask in (lambda bucket: bucket.get('k.json'), lambda bucket: bucket.put('k.json', b'{}')):
                with self.subTest(how=how, then='never a whole one'):
                    r2, bucket = self.serve(fail=lambda method, name, key, count: how)
                    r2.objects[OWN]['k.json'] = b'there'
                    with self.assertRaises(r2s3.S3Error) as raised:
                        ask(bucket)
                    self.assertEqual((raised.exception.status, raised.exception.refused, len(r2.requests), self.sleeps), (None, False, 3, [2, 5]))

    def test_an_answer_that_is_not_http_is_no_answer_and_quotes_nothing_the_host_sent(self):
        def garbled(request, timeout):
            raise http.client.BadStatusLine('what the host sent')
        sleeps = []
        bucket = r2s3.R2Bucket('https://r2.example', OWN, KEY_ID, SECRET, opener=garbled, sleep=sleeps.append)
        for ask in (lambda: bucket.get('k.json'), lambda: bucket.put('k.json', b'{}')):
            sleeps.clear()
            with self.assertRaises(r2s3.S3Error) as raised:
                ask()
            self.assertEqual((raised.exception.status, raised.exception.refused, sleeps), (None, False, [2, 5]))
            self.assertNotIn('what the host sent', str(raised.exception))

    def test_a_redirect_is_not_followed_so_a_signed_request_reaches_no_other_host(self):
        with StandIn(lambda request: (200, {}, b'{"from": "somewhere else"}')) as elsewhere:
            r2, bucket = self.serve(fail=lambda method, name, key, count: elsewhere.url('/a-bucket-preprod/k.json'))
            for ask in (lambda: bucket.get('k.json'), lambda: bucket.put('k.json', b'{}')):
                with self.assertRaises(r2s3.S3Error) as raised:
                    ask()
                self.assertEqual(raised.exception.status, 302)
            self.assertEqual(elsewhere.requests, [])

    def test_no_answer_at_all_stops_it_without_a_status(self):
        self.sleeps = []
        bucket = r2s3.R2Bucket(closed_port().rstrip('/'), OWN, KEY_ID, SECRET, sleep=self.sleeps.append)
        with self.assertRaises(r2s3.S3Error) as raised:
            bucket.get('k.json')
        self.assertEqual((raised.exception.status, raised.exception.refused, self.sleeps), (None, False, [2, 5]))

    def test_a_key_or_a_bucket_this_job_would_never_write_is_refused_before_any_request(self):
        r2, bucket = self.serve()
        for key in ('', '/k.json', 'a//b.json', 'a b.json', 'a?x=1', 'k.json#x', 'k%2Fx.json', '../k.json', f'a/../../{OTHER}/k.json', './k.json', 'a/'):
            with self.assertRaises(ValueError, msg=key):
                bucket.get(key)
        for name in ('', 'A-Bucket', 'a/b', 'a.bucket/..'):
            with self.assertRaises(ValueError, msg=name):
                r2s3.R2Bucket(r2.endpoint, name, KEY_ID, SECRET)
        for key_id, secret in (('', SECRET), (KEY_ID, '')):
            with self.assertRaises(ValueError):
                r2s3.R2Bucket(r2.endpoint, OWN, key_id, secret)
        self.assertEqual(r2.requests, [])


if __name__ == '__main__':
    unittest.main()
