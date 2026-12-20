"""Offline checks for the crawler, task and MCP result."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch("dotenv.load_dotenv"), patch.dict(os.environ, TWITTER_API_KEY="legacy"):
    import twitter_crawler
from mcp_tools import TwitterTool


class TwitterCrawlTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, TWITTER_API_KEY="legacy",
                                     X_SEARCH_ORIGIN="", X_SEARCH_KEY=""))
        self.previous = Path(self.enterContext(tempfile.TemporaryDirectory())) / "previous.json"
        self.previous.write_text('[{"id":"old"}]', encoding="utf-8")
        self.ingest = MagicMock()
        self.queue = MagicMock()
        session = MagicMock()
        self.log = session.return_value.__enter__.return_value.get.return_value
        self.enterContext(patch.dict(sys.modules, {
            "database": SimpleNamespace(SessionLocal=session),
            "config": SimpleNamespace(get_settings=lambda: SimpleNamespace(TWITTER_JSON_PATH=self.previous)),
            "models": MagicMock(),
            "tasks.ingest_existing": SimpleNamespace(ingest_twitter_json_raw=self.ingest),
            "celery_app": SimpleNamespace(task_process_unprocessed=self.queue),
        }))
        self.request = self.enterContext(patch("urllib.request.OpenerDirector.open"))
        self.enterContext(patch("urllib.request.urlopen", self.request))

    async def test_410_fails_without_replaying_previous_file(self):
        self.request.side_effect = HTTPError("https://example.org", 410, "Gone", {}, None)
        result = await TwitterTool.execute("new query")
        self.ingest.assert_not_called()
        self.queue.delay.assert_not_called()
        self.assertFalse(result["success"])
        self.assertEqual(self.log.status, "failed")
        self.assertIn("410", self.log.error_message)
        self.assertEqual(self.request.call_count, 1)

    async def test_empty_page_skips_storage_and_nlp(self):
        self.request.return_value = io.BytesIO(b'{"tweets":[]}')
        result = await TwitterTool.execute("empty")
        self.assertTrue(result["success"])
        self.assertEqual(result["result"]["raw_storage"]["stored"], 0)
        self.ingest.assert_not_called()
        self.queue.delay.assert_not_called()
        self.assertEqual(self.log.posts_found, 0)
        self.assertEqual(json.loads(self.previous.read_text())[0]["id"], "old")

    async def test_new_page_is_ingested_for_the_requested_project(self):
        self.request.return_value = io.BytesIO(b'{"tweets":[{"id":"42","text":"example"}]}')
        self.ingest.return_value = {"stored": 1}
        self.queue.delay.side_effect = ConnectionError("offline")
        result = await TwitterTool.execute("example", project_id=7)
        self.assertTrue(result["success"])
        self.assertEqual(json.loads(self.previous.read_text())[0]["id"], "42")
        self.ingest.assert_called_once_with(7)
        self.queue.delay.assert_called_once_with(7)

    def test_compatible_origin_and_encoding(self):
        self.request.return_value = io.BytesIO(b'{"tweets":[{"id":"42","text":"example"}]}')
        with patch.dict(os.environ, X_SEARCH_ORIGIN="https://read.example/", X_SEARCH_KEY="new"):
            posts = twitter_crawler.scrape_twitter("one & two", "Latest")
        req = self.request.call_args.args[0]
        url = urlsplit(req.full_url)
        self.assertEqual(url.netloc, "read.example")
        self.assertEqual(url.path, "/twitter/tweet/advanced_search")
        self.assertEqual(parse_qs(url.query), {"query": ["one & two"], "queryType": ["Latest"]})
        self.assertEqual(req.get_header("X-api-key"), "new")
        self.assertEqual(posts[0]["id"], "42")

    def test_partial_settings_do_not_reuse_old_key(self):
        with patch.dict(os.environ, X_SEARCH_ORIGIN="https://read.example"):
            with self.assertRaisesRegex(RuntimeError, "X_SEARCH_KEY"):
                twitter_crawler.scrape_twitter("test")
        self.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
