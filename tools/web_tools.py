import re
from typing import Any, Dict, List
from urllib.parse import quote_plus

import requests
from bs4 import BeautifulSoup

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36"
)


def search_web(query: str, max_results: int = 5) -> List[Dict[str, str]]:
    """Search the web via DuckDuckGo HTML endpoint with Wikipedia API fallback."""
    results: List[Dict[str, str]] = []
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7"}

    try:
        url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
        resp = requests.get(url, headers=headers, timeout=10)
        if resp.status_code == 200:
            soup = BeautifulSoup(resp.text, "html.parser")
            for item in soup.select(".result"):
                title_el = item.select_one(".result__title a")
                snippet_el = item.select_one(".result__snippet")
                if not title_el:
                    continue
                title = title_el.get_text(" ", strip=True)
                href = title_el.get("href", "")
                snippet = snippet_el.get_text(" ", strip=True) if snippet_el else ""
                if title and snippet:
                    results.append({"title": title, "url": href, "snippet": snippet})
                if len(results) >= max_results:
                    break
    except Exception:
        pass

    # Fallback or supplement via Wikipedia Indonesia API if results are empty
    if not results:
        for lang in ("id", "en"):
            try:
                wiki_url = (
                    f"https://{lang}.wikipedia.org/w/api.php?"
                    f"action=query&list=search&srsearch={quote_plus(query)}&format=json&utf8=1"
                )
                resp = requests.get(wiki_url, headers=headers, timeout=8)
                if resp.status_code == 200:
                    data = resp.json()
                    for item in data.get("query", {}).get("search", [])[:max_results]:
                        clean_snip = BeautifulSoup(item.get("snippet", ""), "html.parser").get_text(" ", strip=True)
                        title = item.get("title", "")
                        results.append(
                            {
                                "title": f"{title} (Wikipedia {lang.upper()})",
                                "url": f"https://{lang}.wikipedia.org/wiki/{quote_plus(title.replace(' ', '_'))}",
                                "snippet": clean_snip,
                            }
                        )
                    if results:
                        break
            except Exception:
                pass

    return results


def fetch_webpage_text(url: str, max_chars: int = 6000) -> Dict[str, Any]:
    """Fetch and clean text content from a URL for summarization."""
    headers = {"User-Agent": USER_AGENT}
    try:
        resp = requests.get(url, headers=headers, timeout=12)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "header", "footer", "nav", "aside"]):
            tag.decompose()
        title = soup.title.get_text(strip=True) if soup.title else url
        text = soup.get_text(separator="\n", strip=True)
        text = re.sub(r"\n{3,}", "\n\n", text)
        if len(text) > max_chars:
            text = text[:max_chars] + "\n...[dipotong]..."
        return {"ok": True, "title": title, "url": url, "content": text}
    except Exception as e:
        return {"ok": False, "url": url, "error": f"Gagal mengambil halaman `{url}`: {e}"}
