import unittest
from unittest.mock import Mock, patch

from pvagent.retrieval import citations, references


DOI = "10.1234/Test"
SOURCE = {"paperId": "source", "externalIds": {"DOI": DOI.lower()}}
PAPER = {"paperId": "other", "title": "A paper", "year": 2026,
         "abstract": None, "authors": [], "externalIds": {}}


def transport(*responses):
    return Mock(side_effect=[Mock(json=Mock(return_value=row)) for row in responses])


class CitationGraphTests(unittest.TestCase):
    def test_directions_pagination_and_auth(self):
        for lookup, relation, key in ((citations, "citations", "citingPaper"),
                                      (references, "references", "citedPaper")):
            with self.subTest(relation=relation), patch.dict("os.environ", S2_API_KEY="test"):
                http = transport(SOURCE, {"offset": 0, "data": [{key: PAPER}], "next": 1},
                                 {"offset": 1, "data": []})
                self.assertEqual(lookup(http, DOI)["papers"], [PAPER])
                for call in http.call_args_list:
                    self.assertEqual(call.kwargs["headers"], {"x-api-key": "test"})
                for offset, call in enumerate(http.call_args_list[1:]):
                    self.assertTrue(call.args[1].endswith("/DOI:" + DOI + "/" + relation))
                    self.assertEqual(call.kwargs["params"]["offset"], offset)

    def test_valid_empty_graph_and_invalid_queries(self):
        self.assertEqual(citations(transport(SOURCE, {"offset": 0, "data": []}), DOI)["papers"], [])
        http = transport()
        with self.assertRaises(ValueError):
            citations(http, "a title")
        http.assert_not_called()
        with self.assertRaises(ValueError):
            citations(transport(SOURCE), "10.1234/other")

    def test_bad_responses_do_not_become_empty_searches(self):
        for page in ({"error": "unavailable"}, {"offset": 1, "data": []},
                     {"offset": 0, "next": 0, "data": []},
                     {"offset": 0, "data": [{"citedPaper": PAPER}]},
                     {"offset": 0, "data": [{"citingPaper": {"title": 1}}]}):
            with self.subTest(page=page), self.assertRaises(ValueError):
                citations(transport(SOURCE, page), DOI)
