import json
import unittest
from unittest.mock import Mock

import requests

from pvagent.retrieval import web_search


class ExaStreamTests(unittest.TestCase):
    def test_utf8_search_results_preserve_unicode_line_separators(self):
        snippet = "Solar efficiency • 25%\u0085 and tandem\u2028spectra https://example.org/pv"
        result = {"result": {"content": [{"type": "text", "text": snippet}]}, "id": 1, "jsonrpc": "2.0"}
        lines = json.dumps(result, ensure_ascii=False, indent=2).split("\n")
        event = ": keepalive\r\n\r\n" + "\r\n".join("data: " + line for line in lines) + "\r\n\r\n"
        response = requests.Response()
        response.headers["Content-Type"] = "text/event-stream"
        response.encoding = "ISO-8859-1"
        response._content = event.encode("utf-8")
        output = web_search(Mock(return_value=response), "tandem spectra")
        self.assertEqual(output["excerpt"], snippet)
        self.assertEqual(output["urls"], ["https://example.org/pv"])
