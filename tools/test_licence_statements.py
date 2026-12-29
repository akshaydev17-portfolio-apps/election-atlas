"""What the repository says about the licence of Esri India's assembly boundary
layer is a fixed set of sentences, kept in countries/IN/boundary-licence-statements.json.
This test reads the files that file puts in scope, takes the fixed sentences and
field names out, and fails if a word about a licence or about the owner is left.

What it covers: ADR 0006 and data/geo/ac/coverage.json in full; the layer's entry in
countries/IN/sources.json, and any other string of that file that names the layer; and, in the pages, tools, harvesters and other documents listed, every file
that names the layer. What it cannot cover: a sentence that uses none of the words;
a test file, which holds altered sentences on purpose; and text that is not a file
of this repository (a pull request's description, a commit message).

Run from the repository root: python -m unittest discover -s tools -p 'test_*.py'
"""
import json
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FIXED = REPO / "countries" / "IN" / "boundary-licence-statements.json"


def squeeze(text):
    """One line, single spaces, straight quotes, and no Markdown emphasis or quote marks:
    a sentence wrapped across lines or set in bold is still that sentence."""
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    text = re.sub(r"(?m)^\s*(>|//|#|\*|-)+\s?", " ", text)
    text = text.replace("**", "").replace("`", "")
    return " ".join(text.split())


class Guard:
    def __init__(self, doc):
        fixed = [doc["provenance_line"], *doc["statements"], *doc["other_sources"]]
        # longest first, so a sentence is taken out before a shorter one inside it
        self.fixed = sorted((squeeze(s) for s in fixed), key=len, reverse=True)
        self.fields = sorted(doc["fields"], key=len, reverse=True)
        self.words = re.compile("|".join(doc["words"]), re.IGNORECASE)

    def left_over(self, text):
        """The places where a word about a licence or the owner is left once the fixed
        sentences and field names are taken out, each with the text around it."""
        for field in self.fields:
            text = re.sub(rf"(?<![A-Za-z_]){re.escape(field)}(?![A-Za-z_])", " ", text)
        # the one-word field name only where it is written as a name: quoted, or after a dot
        text = re.sub(r"""(?<=['"`.\[])licence(?=['"`\]?:,)=\s])""", " ", text)
        text = squeeze(text)
        for sentence in self.fixed:
            text = re.sub(re.escape(sentence), " ", text, flags=re.IGNORECASE)
        return [text[max(0, m.start() - 60):m.end() + 60].strip() for m in self.words.finditer(text)]


def strings(node):
    if isinstance(node, dict):
        for value in node.values():
            yield from strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from strings(value)
    elif isinstance(node, str):
        yield node


class TheFixedSentences(unittest.TestCase):
    def setUp(self):
        self.doc = json.loads(FIXED.read_text(encoding="utf-8"))
        self.guard = Guard(self.doc)

    def test_the_provenance_line_is_the_recorded_one_everywhere_it_is_kept(self):
        line = self.doc["provenance_line"]
        sources = json.loads((REPO / "countries" / "IN" / "sources.json").read_text(encoding="utf-8"))
        entry = next(b for b in sources["boundaries"] if b["id"] == self.doc["source"])
        coverage = json.loads((REPO / "data" / "geo" / "ac" / "coverage.json").read_text(encoding="utf-8"))
        self.assertEqual(entry["basis"], line)
        self.assertEqual(coverage["sources"][self.doc["source"]]["basis"], line)
        self.assertIn(entry["licence_label"], self.doc["statements"])
        self.assertIn(entry["published_terms"], self.doc["statements"])

    def test_the_adr_and_the_site_data_say_nothing_else_about_the_licence(self):
        for rel in self.doc["scope"]["whole_file"]:
            with self.subTest(file=rel):
                self.assertEqual(self.guard.left_over((REPO / rel).read_text(encoding="utf-8")), [])

    def test_the_sources_file_says_nothing_else_about_the_layer(self):
        rel = self.doc["scope"]["entry_of_the_source"]
        sources = json.loads((REPO / rel).read_text(encoding="utf-8"))
        entry = next(b for b in sources["boundaries"] if b["id"] == self.doc["source"])
        for value in strings(entry):
            self.assertEqual(self.guard.left_over(value), [], value)
        for value in strings(sources):
            if re.search(r"esri", value, re.IGNORECASE):
                self.assertEqual(self.guard.left_over(value), [], value)

    def test_no_other_file_that_names_the_layer_says_anything_else_about_its_licence(self):
        seen = 0
        for pattern in self.doc["scope"]["files_that_name_the_layer"]:
            for path in sorted(REPO.glob(pattern)):
                if not path.is_file() or path == FIXED or "node_modules" in path.parts:
                    continue
                if path.name.startswith("test_") or ".test." in path.name:
                    continue        # tests hold altered sentences on purpose, to show they are refused
                try:
                    text = path.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    continue
                if not re.search(r"esri", text, re.IGNORECASE):
                    continue
                seen += 1
                with self.subTest(file=str(path.relative_to(REPO))):
                    self.assertEqual(self.guard.left_over(text), [])
        self.assertGreaterEqual(seen, 3, "the harvester, its README and the ADR name the layer")

    def test_a_sentence_that_is_not_one_of_them_is_caught(self):
        line = self.doc["provenance_line"]
        self.assertEqual(self.guard.left_over(f"Assembly boundaries: Esri India. {line}"), [])
        self.assertEqual(self.guard.left_over("**Reused under a licence held by the owner**\n(owner statements 2026-12-28)."), [])
        for added in ("The licence is on file.", "The owner said so.", "Export for offline use is fine here.",
                      "Its terms allow this.", "We are permitted to do this.",
                      line.replace("held by the owner", "held by the owner, who vouches for it")):
            self.assertNotEqual(self.guard.left_over(f"{line} {added}"), [], added)

    def test_the_set_is_short_and_this_test_holds_no_sentence_of_its_own(self):
        self.assertLessEqual(len(self.doc["statements"]) + len(self.doc["other_sources"]), 10)
        own = Path(__file__).read_text(encoding="utf-8")
        for sentence in self.doc["statements"][1:]:
            self.assertNotIn(sentence, own)


if __name__ == "__main__":
    unittest.main()
