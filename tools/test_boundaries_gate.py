"""The provenance gate over the assembly maps (check 7) must pass the committed
record and fail on each way a map could arrive without one.

    python3 -m unittest discover -s tools -p 'test_*.py'

The clean case is a small copy of the real thing: Goa's map from Esri India and
its result, Assam's two maps, and coverage.json cut down to those. Each negative
case changes one thing in that copy and asserts the gate names it.
"""
import copy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
sys.path.insert(0, str(TOOLS))
import check_provenance  # noqa: E402
sys.path.insert(0, str(REPO))
from harvest import registry  # noqa: E402

DATA = REPO / 'data'
INPUTS = REPO / 'countries' / 'IN' / 'inputs'
STATES = ('IN-GA', 'IN-AS')


class BoundariesGate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / 'data'
        (self.data / 'geo' / 'ac').mkdir(parents=True)
        self.cov = json.loads((DATA / 'geo' / 'ac' / 'coverage.json').read_text())
        self.cov['checked'] = {s: self.cov['checked'][s] for s in STATES}
        for state in self.cov['checked'].values():
            for m in state['maps'].values():
                shutil.copy(DATA / m['file'], self.data / m['file'])
        for rel in ('results/ac/IN-GA/2022.json', 'results/ac/IN-AS/2021.json', 'results/ac/IN-AS/2026.json'):
            (self.data / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(INPUTS / rel, self.data / rel)
        self.save()

    def save(self):
        (self.data / 'geo' / 'ac' / 'coverage.json').write_text(json.dumps(self.cov))

    def errs(self, boundaries=None):
        return check_provenance.check_boundaries(self.data, boundaries)

    def assertFails(self, needle, boundaries=None):
        self.save()
        errs = self.errs(boundaries)
        self.assertTrue(any(needle in e for e in errs), f'no violation mentions {needle!r}: {errs}')

    def test_the_committed_record_passes(self):
        self.assertEqual(self.errs(), [])
        self.assertEqual(check_provenance.check_boundaries(DATA), [])

    def test_a_data_directory_with_no_assembly_maps_has_nothing_to_check(self):
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(check_provenance.check_boundaries(empty), [])

    def test_a_map_file_the_record_does_not_name_fails(self):
        shutil.copy(DATA / 'geo/ac/IN-GA.json', self.data / 'geo/ac/IN-XX.json')
        self.assertFails('geo/ac/IN-XX.json: a map file that')

    def test_a_missing_record_fails(self):
        (self.data / 'geo/ac/coverage.json').unlink()
        self.assertTrue(any('cannot be read' in e for e in self.errs()))

    def test_a_source_that_is_not_a_registered_boundary_publisher_fails(self):
        self.cov['checked']['IN-GA']['maps']['2008']['source'] = 'somebody'
        self.assertFails("source 'somebody' is not a registered boundary publisher")

    def test_a_fetch_from_another_host_fails(self):
        self.cov['checked']['IN-GA']['maps']['2008']['request'] = 'https://example.org/layer/query?f=geojson'
        self.assertFails('not an https address on a host of its publisher')

    def test_a_fetch_over_http_fails(self):
        m = self.cov['checked']['IN-GA']['maps']['2008']
        m['request'] = m['request'].replace('https://', 'http://')
        self.assertFails('not an https address on a host of its publisher')

    def test_a_map_with_no_sha256_or_fetch_time_fails(self):
        m = self.cov['checked']['IN-GA']['maps']['2008']
        del m['sha256']
        m['fetched_at'] = 'yesterday'
        self.assertFails('no sha256 of what was fetched')
        self.assertFails('no fetched_at')

    def test_a_file_that_is_not_the_bytes_recorded_fails(self):
        path = self.data / 'geo/ac/IN-GA.json'
        path.write_bytes(path.read_bytes() + b'\n')
        self.assertFails('bytes, the record says')

    def test_a_map_with_a_seat_missing_fails(self):
        path = self.data / 'geo/ac/IN-GA.json'
        topo = json.loads(path.read_text())
        topo['objects']['acs']['geometries'].pop()
        path.write_text(json.dumps(topo))
        self.assertFails('does not hold seats 1 to 40, each once')

    def test_weakening_the_reuse_wording_in_the_record_fails(self):
        self.cov['sources']['esri-india']['basis'] = 'Open data.'
        self.assertFails('sources.esri-india.basis does not say what the registry says')

    def test_dropping_the_published_terms_from_the_record_fails(self):
        del self.cov['sources']['esri-india']['published_terms']
        self.assertFails('sources.esri-india lacks published_terms')

    def test_a_registry_that_drops_the_basis_of_an_owner_held_licence_fails(self):
        boundaries = copy.deepcopy(registry.boundary_publishers())
        del boundaries['esri-india']['basis']
        self.assertFails('must record its published_terms and the basis', boundaries)

    def test_an_election_keyed_to_a_map_the_legislature_does_not_have_fails(self):
        self.cov['checked']['IN-AS']['cycles']['2021'] = '1951'
        self.assertFails('IN-AS 2021 is keyed to a map (1951)')

    def test_a_result_held_on_another_map_than_the_record_says_fails(self):
        self.cov['checked']['IN-AS']['cycles']['2021'] = '2023'
        self.assertFails('results/ac/IN-AS/2021.json: held on map 1976, but coverage.json keys 2021 to map 2023')

    def test_a_result_for_a_seat_that_is_not_on_its_map_fails(self):
        path = self.data / 'results/ac/IN-GA/2022.json'
        doc = json.loads(path.read_text())
        doc['constituencies']['41'] = doc['constituencies']['40']
        path.write_text(json.dumps(doc))
        self.assertFails("seats ['41'] are not on map 2008")

    def test_a_current_map_under_another_name_fails(self):
        self.cov['checked']['IN-AS']['current'] = '1976'
        self.assertFails('the current map must be one of its maps, in geo/ac/IN-AS.json')

    def test_the_gate_as_a_whole_runs_this_check(self):
        self.cov['checked']['IN-GA']['maps']['2008']['source'] = 'somebody'
        self.save()
        self.assertTrue(any('registered boundary publisher' in e for e in check_provenance.check(self.data)))


class BoundaryRegistry(unittest.TestCase):
    def test_every_boundary_publisher_is_complete_and_https(self):
        pubs = registry.boundary_publishers()
        self.assertEqual(sorted(pubs), ['datameet', 'esri-india'])
        for pid, entry in pubs.items():
            for key in registry.BOUNDARY_KEYS:
                self.assertTrue(entry.get(key), f'{pid} lacks {key}')

    def test_the_esri_india_entry_says_what_it_is_reused_on(self):
        esri = registry.boundary_publishers()['esri-india']
        self.assertEqual(esri['name'], 'Esri India')
        self.assertEqual(esri['url'], 'https://www.arcgis.com/home/item.html?id=b3404a82175444a49fdb1ce223ff8b6c')
        self.assertEqual(esri['basis'], 'Reused under a licence held by the owner (owner statements 2026-12-28).')
        self.assertIn('not permitted to export data for offline use', esri['published_terms'])

    def test_datameet_is_recorded_under_its_own_licence(self):
        self.assertEqual(registry.boundary_publishers()['datameet']['licence'], 'CC-BY-2.5-IN')

    def test_boundary_publishers_are_not_result_publishers(self):
        self.assertFalse(set(registry.boundary_publishers()) & set(registry.publishers()))


if __name__ == '__main__':
    unittest.main()
