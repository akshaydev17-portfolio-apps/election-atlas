-- The United Kingdom: its country row and its publisher, the mirror of
-- countries/GB/sources.json (tools/check_provenance.py --db compares the publisher
-- row with that file, field for field). New rows only: nothing that exists is
-- rewritten. The election results themselves are not written here; they come from a
-- national record through backend/d1/ingest_national.py.
--
-- `licence` and `licence_url` are what the publisher's own pages said when they were
-- read on `licence_checked`: the footer of electionresults.parliament.uk offers its
-- content "under the Open Parliament Licence", and the licence text (version 3.0)
-- asks for the attribution statement the country page prints.

INSERT INTO country (code, name, slug) VALUES ('GB', 'United Kingdom', 'united-kingdom');

INSERT INTO publisher (id, country, name, hosts, licence, licence_url, licence_checked) VALUES
  ('gb-parliament', 'GB', 'UK Parliament (House of Commons Library)', '["electionresults.parliament.uk"]',
   'open-parliament-licence-v3.0',
   'https://www.parliament.uk/site-information/copyright-parliament/open-parliament-licence/', '2026-12-28');
