import os
import requests
from dotenv import load_dotenv

load_dotenv()


class YouTubeStats:
    def __init__(self, channel_id=None):
        self.channel_id = channel_id or os.getenv("YOUTUBE_CHANNEL_ID", "UCPUS-XlXHCF4PntvyV-WVKg")
        self.api_key = os.getenv("YOUTUBE_API_KEY")
        self.base_url = "https://www.googleapis.com/youtube/v3/channels"

    def fetch_stats(self):
        """Fetch subscriber count, view count, and video count for the channel."""
        if not self.api_key:
            return {"error": "API Key missing. Add YOUTUBE_API_KEY to your environment."}

        params = {
            "part": "statistics",
            "id": self.channel_id,
            "key": self.api_key,
        }

        try:
            response = requests.get(self.base_url, params=params, timeout=8)
            response.raise_for_status()
            data = response.json()

            if "items" in data and len(data["items"]) > 0:
                stats = data["items"][0]["statistics"]
                return {
                    "subscribers": stats.get("subscriberCount", "0"),
                    "views": stats.get("viewCount", "0"),
                    "videos": stats.get("videoCount", "0"),
                }
            return {"error": "Channel not found."}
        except Exception:
            return {"error": "Unable to fetch YouTube channel statistics right now."}

    def fetch_recent_videos(self, count=6, page_token=None):
        """Fetch recent videos from the channel with pagination support."""
        if not self.api_key:
            return {"error": "API Key missing."}

        url = "https://www.googleapis.com/youtube/v3/search"
        params = {
            "part": "snippet",
            "channelId": self.channel_id,
            "maxResults": count,
            "order": "date",
            "type": "video",
            "key": self.api_key,
        }
        if page_token:
            params["pageToken"] = page_token

        try:
            response = requests.get(url, params=params, timeout=8)
            response.raise_for_status()
            data = response.json()

            videos = []
            for item in data.get("items", []):
                snippet = item["snippet"]
                thumbs = snippet.get("thumbnails", {})
                thumb_url = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
                videos.append({
                    "id": item["id"]["videoId"],
                    "title": snippet["title"],
                    "thumbnail": thumb_url,
                    "published": snippet["publishedAt"],
                })
            return {
                "videos": videos,
                "nextPageToken": data.get("nextPageToken"),
            }
        except Exception:
            return {"error": "Unable to fetch YouTube videos right now."}

    def search_videos(self, query, count=6):
        """Search for videos within the channel."""
        if not self.api_key:
            return {"error": "API Key missing."}

        url = "https://www.googleapis.com/youtube/v3/search"
        params = {
            "part": "snippet",
            "channelId": self.channel_id,
            "q": query,
            "maxResults": count,
            "order": "relevance",
            "type": "video",
            "key": self.api_key,
        }

        try:
            response = requests.get(url, params=params, timeout=8)
            response.raise_for_status()
            data = response.json()

            videos = []
            for item in data.get("items", []):
                snippet = item["snippet"]
                thumbs = snippet.get("thumbnails", {})
                thumb_url = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
                videos.append({
                    "id": item["id"]["videoId"],
                    "title": snippet["title"],
                    "thumbnail": thumb_url,
                    "published": snippet["publishedAt"],
                })
            return videos
        except Exception:
            return {"error": "Unable to search YouTube videos right now."}

    def format_number(self, num_str):
        """Convert raw numbers into compact format (e.g., 1190 -> 1.19K)."""
        try:
            num = int(num_str)
            if num >= 1000000:
                return f"{num / 1000000:.2f}M"
            if num >= 1000:
                return f"{num / 1000:.2f}K"
            return str(num)
        except Exception:
            return num_str
