#!/usr/bin/env python3
"""The provenance gate for a source that is asked by POST: the cached answer is the one to that URL, method and body.

    python3 -m unittest discover -s tools -p 'test_*.py'

The MPLADS portal answers every question at one of eight addresses, and what is
asked is in the body. A source block for such an answer carries
`request: {"method": "POST", "body": ...}`; without it two answers from one
address could not be told apart, and the sha256 of one could be checked against
the bytes of another.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harvest.common import cache_path, request_key, sha256_bytes  # noqa: E402
from harvest.validate import validate  # noqa: E402

URL = 'https://mplads.mospi.gov.in/rest/PreLoginDashboardData/getTilesData'
ONE, OTHER = {'method': 'POST', 'body': '{"uname":"1,2,3,2,7"}'}, {'method': 'POST', 'body': '{"uname":"1,2,4,2,7"}'}
ONE_BYTES, OTHER_BYTES = b'{"Works Recommended":["1"]}', b'{"Works Recommended":["2"]}'


def block(asked=ONE, answer=ONE_BYTES, **over):
    found = {'publisher': 'mospi-mplads', 'url': URL, 'sha256': sha256_bytes(answer), 'fetched_at': '2026-12-30T05:00:00Z'}
    if asked is not None:
        found['request'] = asked
    found.update(over)
    return found


def record(*blocks):
    return {'provenance': 'published', 'source': blocks[0], 'sources': list(blocks[1:]), 'data': {}}


class TheRequestField(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        cache_path(self.cache, URL, ONE).write_bytes(ONE_BYTES)
        cache_path(self.cache, URL, OTHER).write_bytes(OTHER_BYTES)

    def test_two_requests_to_one_address_are_two_cached_answers(self):
        self.assertNotEqual(cache_path(self.cache, URL, ONE), cache_path(self.cache, URL, OTHER))
        self.assertNotEqual(cache_path(self.cache, URL, ONE), cache_path(self.cache, URL))
        self.assertEqual(validate(record(block(), block(OTHER, OTHER_BYTES)), self.cache), [])

    def test_a_source_without_the_field_is_keyed_by_its_address_alone_as_it_always_was(self):
        self.assertEqual(request_key(URL), URL)
        self.assertEqual(cache_path(self.cache, URL).name, f'{sha256_bytes(URL.encode())[:16]}-getTilesData')
        cache_path(self.cache, URL).write_bytes(b'by GET')
        self.assertEqual(validate(record(block(None, b'by GET')), self.cache), [])

    def test_the_hash_of_one_answer_is_not_accepted_for_another_request_to_the_same_address(self):
        problems = validate(record(block(OTHER, ONE_BYTES)), self.cache)
        self.assertEqual(len(problems), 1)
        self.assertIn('source.sha256 does not match the cached copy of POST ' + URL, problems[0])

    def test_a_request_that_was_never_fetched_has_no_cached_copy(self):
        never = {'method': 'POST', 'body': '{"uname":"9,9,9,2,7"}'}
        problems = validate(record(block(never, ONE_BYTES)), self.cache)
        self.assertEqual(len(problems), 1)
        self.assertIn('no cached copy of POST', problems[0])
        unchecked = []
        self.assertEqual(validate(record(block(never, ONE_BYTES)), self.cache, unchecked), [])
        self.assertEqual(len(unchecked), 1)

    def test_a_request_field_in_any_other_shape_is_refused_and_its_hash_is_not_looked_up(self):
        for wrong in (None, 'POST', {}, {'method': 'POST'}, {'body': '{}'}, {'method': 'GET', 'body': ''}, {'method': 'post', 'body': '{}'},
                      {'method': 'POST', 'body': {'uname': '1'}}, {'method': 'POST', 'body': b'{}'.decode(), 'note': 'more'}):
            with self.subTest(request=wrong):
                problems = validate(record(block(ONE, ONE_BYTES, request=wrong)), self.cache)
                self.assertEqual(problems, ['source.request must be {method: POST, body: text} and nothing else'])

    def test_it_is_checked_in_every_source_block_and_without_a_cache_too(self):
        doc = record(block(), block(OTHER, OTHER_BYTES, request={'method': 'DELETE', 'body': ''}))
        self.assertEqual(validate(doc, None, []), ['sources[0].request must be {method: POST, body: text} and nothing else'])
        self.assertEqual(validate(record(block(), block(OTHER, OTHER_BYTES)), None, []), [])

    def test_an_empty_body_is_a_body(self):
        nothing = {'method': 'POST', 'body': ''}
        cache_path(self.cache, URL, nothing).write_bytes(b'{}')
        self.assertNotEqual(cache_path(self.cache, URL, nothing), cache_path(self.cache, URL))
        self.assertEqual(validate(record(block(nothing, b'{}')), self.cache), [])

    def test_the_publisher_and_host_rules_still_hold_for_a_post(self):
        elsewhere = block(url='https://example.org/rest/getTilesData')
        self.assertTrue(any('does not belong to mospi-mplads' in problem for problem in validate(record(elsewhere), None, [])))


if __name__ == '__main__':
    unittest.main()
