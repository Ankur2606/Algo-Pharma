import os
import sys
from pathlib import Path

# Insert backend directory to python path to resolve absolute imports
sys.path.insert(0, str(Path(__file__).parent.resolve()))

import json
import urllib.error
import urllib.request
import urllib.parse
from datetime import datetime
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Enable UTF-8 printing for emojis on Windows (only when run directly, not when imported by MCP)
if __name__ == "__main__" and sys.stdout.encoding.lower() != 'utf-8':
    sys.stdout.reconfigure(encoding='utf-8')

# ── CONFIG ────────────────────────────────────────────────────────────────────
TWITTER_API_KEY = os.getenv("TWITTER_API_KEY")
SEARCH_QUERY    = "dolo 365 medicine side effects"
QUERY_TYPE      = "Top"      # "Top" or "Latest"
OUTPUT_FILE     = "data/twitter_dolo365_results.json"
# ─────────────────────────────────────────────────────────────────────────────

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward the API key to a redirect target.


def scrape_twitter(query: str, query_type: str = "Top") -> list[dict]:
    """Fetch one search page. An unavailable source is not an empty result."""
    origin = os.getenv("X_SEARCH_ORIGIN", "").strip()
    key = os.getenv("X_SEARCH_KEY", "").strip()
    if origin or key:
        parsed = urllib.parse.urlsplit(origin)
        if (not key or parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
            raise RuntimeError("Set a trusted HTTPS X_SEARCH_ORIGIN and its own X_SEARCH_KEY.")
    else:
        origin, key = "https://api.twitterapi.io", TWITTER_API_KEY
        if not key:
            raise RuntimeError("Twitter search is not configured.")

    params = urllib.parse.urlencode({"query": query, "queryType": query_type})
    req = urllib.request.Request(
        f"{origin.rstrip('/')}/twitter/tweet/advanced_search?{params}",
        headers={"X-API-Key": key},
    )
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=15) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 410:
            raise RuntimeError("X search endpoint retired (410). Check X_SEARCH_ORIGIN and X_SEARCH_KEY.") from exc
        raise RuntimeError(f"X search failed (HTTP {exc.code}).") from exc
    except (OSError, ValueError) as exc:
        raise RuntimeError("Unable to read X search results.") from exc

    if not isinstance(data, dict) or data.get("status") == "error" or not isinstance(data.get("tweets"), list):
        raise RuntimeError("Invalid X search response.")
    tweets_data = data["tweets"]
    posts = []
    
    for item in tweets_data:
        # Normalize fields
        author = item.get("author", {})
        # Twitter does not have a native "title" field.
        # Fallback to hashtags if present, otherwise use the search query.
        hashtags = [h.get("text") for h in item.get("entities", {}).get("hashtags", [])]
        if hashtags:
            synthetic_title = f"Tweet about #{', #'.join(hashtags)}"
        else:
            synthetic_title = f"Topic: {query}"

        full_text = item.get("text", "")
        post = {
            "id":           item.get("id", ""),
            "title":        synthetic_title,
            "description":  full_text,
            "url":          item.get("url", ""),
            "permalink":    item.get("url", ""),
            "author":       author.get("userName", ""),
            "author_name":  author.get("name", ""),
            "score":        item.get("likeCount", 0),
            "num_comments": item.get("replyCount", 0),
            "retweets":     item.get("retweetCount", 0),
            "views":        item.get("viewCount", 0),
            "created_utc":  item.get("createdAt", ""),
        }
        posts.append(post)

    return posts

def main():
    start = datetime.now()

    try:
        posts = scrape_twitter(SEARCH_QUERY, QUERY_TYPE)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return

    if not posts:
        print("⚠️  No matching posts returned.")
        return

    # Save to JSON
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(posts, f, ensure_ascii=False, indent=2, default=str)

    elapsed = (datetime.now() - start).seconds
    print(f"\n✅ Saved {len(posts)} tweets → '{OUTPUT_FILE}'  ({elapsed}s)")
    print(f"{'─'*55}")

    # Preview first result
    p = posts[0]
    print(f"\n📌 Sample tweet #1:")
    print(f"  Author     : @{p['author']} ({p['author_name']})")
    print(f"  Likes      : {p['score']} | Replies: {p['num_comments']} | Retweets: {p['retweets']}")
    desc = str(p['description'])[:200].replace('\n', ' ')
    print(f"  Text       : {desc}..." if len(desc) == 200 else f"  Text       : {desc}")
    print(f"  URL        : {p['url']}")

if __name__ == "__main__":
    main()
