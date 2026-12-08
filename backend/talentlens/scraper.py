"""GitHub repository scraper service."""
from __future__ import annotations

import logging
import math
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import requests
from bs4 import BeautifulSoup

from .security import validate_github_username
from .settings import settings
from .utils import unique_preserve_order

logger = logging.getLogger(__name__)


class GitHubScraper:
    """Scrape GitHub profiles and repository data."""

    def __init__(self):
        self.timeout = settings.GITHUB_SCRAPE_TIMEOUT
        self.fallback_api = settings.GITHUB_FALLBACK_API.rstrip("/")

    def analyze_profile(self, github_url: str) -> Dict[str, Any]:
        """
        Analyze GitHub profile and scrape repositories.

        Uses a multi-tier fallback strategy:
        1. GitHub REST API (public, 60 req/hr unauthenticated)
        2. Direct HTML scraping (no rate limit, best effort)
        3. External fallback API (githubrepoanalyser)
        """
        if not github_url or not self._is_valid_github_url(github_url):
            return self._empty_response()

        try:
            username = self._extract_username(github_url)
            if not username:
                return self._empty_response()

            canonical_url = f"https://github.com/{username}"

            # Tier 1: GitHub REST API (repositories first to preserve unauthenticated quota)
            repos, api_rate_limited = self._scrape_repos_api(username)
            github_email: Optional[str] = None
            if repos:
                if not api_rate_limited:
                    github_email = self._extract_user_email(username)
                logger.info("GitHub data for %s via REST API (%d repos)", username, len(repos))
                return self._build_success_response(
                    username=username,
                    github_url=canonical_url,
                    email=github_email,
                    repos=repos,
                    source="github_api",
                )

            # Tier 2: Direct HTML scraping
            logger.info("GitHub API returned no repos for %s, trying HTML scrape", username)
            repos = self._scrape_repos_html(username)
            if repos:
                logger.info("GitHub data for %s via HTML scrape (%d repos)", username, len(repos))
                return self._build_success_response(
                    username=username,
                    github_url=canonical_url,
                    email=None,
                    repos=repos,
                    source="html_scrape",
                )

            # Tier 3: External fallback API with retry
            logger.info("HTML scrape returned no repos for %s, trying fallback API", username)
            result = self._scrape_fallback_with_retry(canonical_url, username=username, retries=1)
            if result and result.get("repositories"):
                return result

            logger.warning("All GitHub scraping methods failed for %s", username)
            note = (
                "GitHub API rate limit reached; repositories could not be fetched automatically."
                if api_rate_limited
                else "No public repositories could be retrieved for this GitHub profile."
            )
            return self._empty_response(fallback_url=canonical_url, note=note, username=username)

        except Exception as e:
            logger.error("Error analyzing GitHub profile %s: %s", github_url, str(e))
            return self._empty_response(note="GitHub profile analysis failed.")

    def _build_success_response(
        self,
        *,
        username: str,
        github_url: str,
        email: Optional[str],
        repos: List[Dict[str, Any]],
        source: str,
    ) -> Dict[str, Any]:
        languages = unique_preserve_order([r.get("language") or "" for r in repos if r.get("language")])
        descriptions = [r["description"] for r in repos if r.get("description")][:6]
        return {
            "username": username,
            "github_url": github_url,
            "email": email,
            "repositories": repos,
            "primary_languages": languages,
            "project_descriptions": descriptions,
            "source": source,
            "fallback_url": github_url,
            "note": None,
            "profile_quality_score": round(self._score_profile(repos), 1),
        }

    def _extract_user_email(self, username: str) -> Optional[str]:
        """Extract public email from GitHub user profile API."""
        try:
            api_url = f"https://api.github.com/users/{username}"
            headers = {"User-Agent": "TalentLens-HR-Assistant"}
            response = requests.get(api_url, headers=headers, timeout=self.timeout)
            if response.status_code == 200:
                email = response.json().get("email")
                if email:
                    logger.info("Extracted email from GitHub profile for %s", username)
                    return email
        except Exception as e:
            logger.warning("Could not extract email from GitHub for %s: %s", username, e)
        return None

    @staticmethod
    def _estimate_repo_quality_from_api(repo: Dict[str, Any]) -> float:
        """Compute deterministic repository completeness/quality score (0-100) from API metadata."""
        score = 35.0  # Base score for an existing public repository
        if repo.get("description"):
            desc_len = len(str(repo.get("description") or "").strip())
            score += 20.0 if desc_len >= 30 else 12.0
        if repo.get("language"):
            score += 12.0
        topics = repo.get("topics") or []
        if topics:
            score += min(len(topics) * 3.0, 10.0)
        if repo.get("homepage"):
            score += 8.0
        if repo.get("license"):
            score += 5.0
        if int(repo.get("size") or 0) > 50:
            score += 5.0
        if not repo.get("archived"):
            pushed_at = repo.get("pushed_at")
            if pushed_at:
                try:
                    pushed_dt = datetime.fromisoformat(str(pushed_at).replace("Z", "+00:00"))
                    age_days = (datetime.now(timezone.utc) - pushed_dt).days
                    if age_days <= 180:
                        score += 10.0
                    elif age_days <= 365:
                        score += 5.0
                except ValueError:
                    pass
        else:
            score -= 10.0
        if repo.get("fork") and int(repo.get("stargazers_count") or 0) == 0:
            score -= 15.0
        return round(max(10.0, min(100.0, score)), 1)

    def _scrape_repos_api(self, username: str, max_repos: int = 10) -> tuple[List[Dict[str, Any]], bool]:
        """Fetch repositories from GitHub REST API, prioritizing original non-fork work."""
        try:
            api_url = f"https://api.github.com/users/{username}/repos?sort=pushed&per_page={max(max_repos, 15)}"
            headers = {"User-Agent": "TalentLens-HR-Assistant"}
            response = requests.get(api_url, headers=headers, timeout=self.timeout)

            if response.status_code == 200:
                repos_data = response.json()
                if not isinstance(repos_data, list):
                    return [], False

                # Prefer original (non-fork) repos, falling back to forks only if needed
                originals = [r for r in repos_data if isinstance(r, dict) and not r.get("fork")]
                forks = [r for r in repos_data if isinstance(r, dict) and r.get("fork")]
                ordered = (originals + forks)[:max_repos]

                repos: List[Dict[str, Any]] = []
                for repo in ordered:
                    repos.append({
                        "name": repo.get("name", "unknown"),
                        "url": repo.get("html_url", f"https://github.com/{username}/{repo.get('name')}"),
                        "description": repo.get("description"),
                        "language": repo.get("language"),
                        "stars": int(repo.get("stargazers_count") or 0),
                        "forks": int(repo.get("forks_count") or 0),
                        "readme_quality_score": self._estimate_repo_quality_from_api(repo),
                        "commit_frequency": "archived" if repo.get("archived") else "active",
                    })
                return repos, False

            rate_limited = response.status_code in (403, 429)
            logger.warning("GitHub API returned status %s for %s", response.status_code, username)
            return [], rate_limited

        except requests.exceptions.Timeout:
            logger.warning("GitHub API timeout for %s", username)
            return [], False
        except requests.exceptions.ConnectionError:
            logger.warning("GitHub API connection error for %s", username)
            return [], False
        except Exception as e:
            logger.error("Error fetching GitHub profile via API for %s: %s", username, str(e))
            return [], False

    def _scrape_repos_html(self, username: str, max_repos: int = 10) -> List[Dict[str, Any]]:
        """Scrape repositories from a GitHub profile page via HTML as a rate-limit fallback."""
        try:
            profile_url = f"https://github.com/{username}?tab=repositories"
            headers = {"User-Agent": "Mozilla/5.0 (compatible; TalentLens)"}
            response = requests.get(profile_url, headers=headers, timeout=self.timeout)

            if response.status_code != 200:
                return []

            soup = BeautifulSoup(response.content, "html.parser")
            repo_elements = soup.find_all("li", {"itemprop": "owns"})

            repos: list[dict[str, Any]] = []
            for elem in repo_elements[:max_repos]:
                try:
                    name_tag = elem.find("a", {"itemprop": "name codeRepository"})
                    if not name_tag:
                        continue
                    name = name_tag.get_text(strip=True)
                    url = f"https://github.com{name_tag.get('href', '')}"

                    desc_tag = elem.find("p", {"itemprop": "description"})
                    description = desc_tag.get_text(strip=True) if desc_tag else None

                    lang_tag = elem.find("span", {"itemprop": "programmingLanguage"})
                    language = lang_tag.get_text(strip=True) if lang_tag else None

                    star_tag = elem.find("a", href=re.compile(r"/stargazers"))
                    stars = 0
                    if star_tag:
                        star_text = star_tag.get_text(strip=True).replace(",", "")
                        stars = int(re.sub(r"\D", "", star_text) or 0)

                    fork_tag = elem.find("a", href=re.compile(r"/forks"))
                    forks = 0
                    if fork_tag:
                        fork_text = fork_tag.get_text(strip=True).replace(",", "")
                        forks = int(re.sub(r"\D", "", fork_text) or 0)

                    quality = 45.0 + (20.0 if description else 0.0) + (10.0 if language else 0.0)
                    repos.append({
                        "name": name,
                        "url": url,
                        "description": description,
                        "language": language,
                        "stars": stars,
                        "forks": forks,
                        "readme_quality_score": min(100.0, quality),
                        "commit_frequency": "unknown",
                    })
                except Exception:
                    continue

            return repos

        except requests.exceptions.Timeout:
            logger.warning("HTML scrape timeout for %s", username)
            return []
        except Exception as e:
            logger.warning("HTML scrape failed for %s: %s", username, e)
            return []

    def _scrape_fallback_with_retry(
        self,
        github_url: str,
        *,
        username: str,
        retries: int = 1,
        backoff: float = 0.5,
    ) -> Dict[str, Any]:
        """Try GitHub Repo Analyzer API as fallback with bounded retry."""
        for attempt in range(retries + 1):
            try:
                fallback_url = f"{self.fallback_api}/api/v1/user/{username}"
                response = requests.get(fallback_url, timeout=self.timeout)

                if response.status_code == 200:
                    data = response.json()
                    raw_repos = data.get("repositories", [])
                    if isinstance(raw_repos, list) and raw_repos:
                        repos = [
                            {
                                "name": r.get("name", "unknown"),
                                "url": r.get("url") or f"https://github.com/{username}/{r.get('name', '')}",
                                "description": r.get("description"),
                                "language": r.get("language"),
                                "stars": int(r.get("stars") or 0),
                                "forks": int(r.get("forks") or 0),
                                "readme_quality_score": float(r.get("readme_quality_score") or 60.0),
                                "commit_frequency": str(r.get("commit_frequency") or "unknown"),
                            }
                            for r in raw_repos[:10]
                            if isinstance(r, dict)
                        ]
                        if repos:
                            logger.info("Fallback API succeeded for %s on attempt %d", username, attempt + 1)
                            return self._build_success_response(
                                username=username,
                                github_url=github_url,
                                email=None,
                                repos=repos,
                                source="fallback_api",
                            )

                logger.warning("Fallback API returned status %s for %s (attempt %d)", response.status_code, username, attempt + 1)

            except requests.exceptions.Timeout:
                logger.warning("Fallback API timeout for %s (attempt %d)", username, attempt + 1)
            except requests.exceptions.ConnectionError:
                logger.warning("Fallback API connection error for %s (attempt %d)", username, attempt + 1)
            except Exception as e:
                logger.warning("Fallback API error for %s: %s (attempt %d)", username, e, attempt + 1)

            if attempt < retries:
                time.sleep(backoff * (attempt + 1))

        return self._empty_response(fallback_url=github_url)

    def _score_profile(self, repos: List[Dict[str, Any]]) -> float:
        """Score overall GitHub profile quality (0-100) using diminishing returns on stars/forks."""
        if not repos:
            return 0.0

        repo_count = len(repos)
        score = min(repo_count * 4.0, 20.0)

        avg_stars = sum(int(r.get("stars") or 0) for r in repos) / repo_count
        score += min(math.log1p(avg_stars) * 6.0, 25.0)

        avg_readme = sum(float(r.get("readme_quality_score") or 0.0) for r in repos) / repo_count
        score += avg_readme * 0.35

        languages = {r.get("language") for r in repos if r.get("language")}
        score += min(len(languages) * 5.0, 20.0)

        return min(score, 100.0)

    def _is_valid_github_url(self, url: str) -> bool:
        if not url:
            return False
        return "github.com/" in url.lower()

    def _extract_username(self, github_url: str) -> Optional[str]:
        if not github_url:
            return None
        match = re.search(r"github\.com/([A-Za-z0-9_.-]+)", github_url, re.IGNORECASE)
        if match:
            return validate_github_username(match.group(1))
        return None

    def _empty_response(
        self,
        *,
        fallback_url: Optional[str] = None,
        note: Optional[str] = None,
        username: Optional[str] = None,
    ) -> Dict[str, Any]:
        return {
            "username": username,
            "repositories": [],
            "primary_languages": [],
            "project_descriptions": [],
            "source": None,
            "fallback_url": fallback_url,
            "note": note,
            "profile_quality_score": 0.0,
        }
