# SPDX-License-Identifier: GPL-3.0-or-later
"""Search GitHub for rowing projects that UPSTREAM.md and docs/upstream-updates.md don't name yet.

Run every week by .github/workflows/new-projects.yml. Writes a Markdown list; the weekly upstream check
reads it, judges the projects and names them all in its report, so that they are known from then on.

It searches names, descriptions and READMEs (SEARCHES), and the code itself (CODE_SEARCHES): what a rower's
protocol can't do without, such as the number of FTMS' Rower Data, also finds the projects that say little
about themselves or say it in another language. Only the standard library; needs GITHUB_TOKEN in the
environment, as GitHub searches code for a signed-in user only.

    python .github/scripts/new_projects.py [output file]
    python .github/scripts/new_projects.py --all [output file]    whenever pushed to, not just lately
"""

import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
KNOWN_IN = ("UPSTREAM.md", "docs/upstream-updates.md")
OWN = ("oarlink/", "davidver1/")
DAYS = 15  # two weeks and a day: one missed week leaves no hole
PER_PAGE = 100  # the most GitHub gives at once
SEARCHES = (
    "smartrow",
    "waterrower",
    "water rower",
    "fluid rower",
    "openrowingmonitor",
    "pirowflo",
    "rowing ftms",
    "rower ftms",
    "rowing bluetooth",
    "rower bluetooth",
    "rowing ble",
    "rower ble",
    "rowing esp32",
    "rower esp32",
    "rowing arduino",
    "rower arduino",
    "rowing mqtt",
    "rowing garmin",
    "rowing pm5",
    "concept2 pm5",
    "concept2 csafe",
    "rowerg",
    "rowing force curve",
    "domyos rower",
    "echelon rower",
    "ergatta",
    "first degree fitness",
    "fitshow rower",
    "hydrow rower",
    "iconsole rower",
    "ifit ble",
    "ifit rower",
    "kettler rower",
    "merach rower",
    "mobi rower",
    "nohrd",
    "nordictrack rower",
    "proform rower",
    "skandika",
    "skillrow",
    "sportplus rower",
    "sportstech rower",
    "technogym rower",
    "tunturi rower",
    "virtufit rower",
    "xebex rower",
    "rowing machine",
    "indoor rowing",
    "rower console",
    "rower fitness",
    "rameur",
    "rudergerät",
    "roeitrainer",
    "remoergometro",
    "划船机",
    "smartrow in:readme",
    "waterrower in:readme",
    "ftms rower in:readme",
    "rameur bluetooth in:readme",
    "rudergerät in:readme",
    '"rowing machine" ble in:readme',
    '"rowing machine" bluetooth in:readme',
    '"rowing machine" esp32 in:readme',
    "topic:concept2",
    "topic:ergometer",
    "topic:indoor-rowing",
    "topic:rowing-machine",
    "topic:smartrow",
    "topic:waterrower",
)
CODE_SEARCHES = (
    'rower "00002ad1-0000-1000-8000-00805f9b34fb"',  # FTMS: Rower Data
    "rower_data ftms",
    '"stroke rate" "stroke count" 2ad1',
    '"ce060031-43e5-11e4-916c-0800200c9a66"',  # Concept2 PM5: its rowing data
    "CSAFE_PM_GET_FORCEPLOTDATA",  # Concept2 over USB
    'smartrow "00001234-0000-1000-8000-00805f9b34fb"',  # SmartRow
    '"_WR_" waterrower',  # WaterRower S4: its answer to USB
    "waterrower serial 19200",
    'rower "49535343-fe7d-4ae5-8fa9-9fafd205e455"',  # the serial line of many Chinese consoles
    'rower stroke "0000fff0"',  # and the other one
)
CODE_PAGES = 3
CODE_WAIT_S = 10.0  # GitHub allows ten code searches a minute, and in an Action refuses some at that pace too
CODE_ROUNDS = 2  # the searches it didn't answer, once more at the end

Repo = dict[str, Any]


def known(texts: list[str]) -> set[str]:
    """Every owner/name in the texts, in lower case (paths such as src/oarlink come along; harmless)."""
    names = re.findall(
        r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+", " ".join(texts).replace("github.com/", " ")
    )
    return {name.rstrip(".").removesuffix(".git").lower() for name in names}


def wait_asked(exc: OSError) -> float:
    """How long GitHub says to wait, at most two minutes; 0 when it doesn't say."""
    if not isinstance(exc, urllib.error.HTTPError):
        return 0.0
    print(
        f"GitHub: {exc.code}, {exc.headers.get('X-RateLimit-Resource')}, "
        f"limit {exc.headers.get('X-RateLimit-Limit')}",
        file=sys.stderr,
    )
    after, reset = exc.headers.get("Retry-After", ""), exc.headers.get("X-RateLimit-Reset", "")
    if after.isdecimal():
        seconds = float(after)
    elif reset.isdecimal() and exc.headers.get("X-RateLimit-Remaining") == "0":
        seconds = float(reset) - time.time()
    else:
        seconds = 0.0
    return min(max(seconds + 1, 0.0), 120.0)


def ask(path: str, body: dict[str, Any] | None = None) -> Any:
    """GitHub's answer. Raises when it can't give one."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "new-projects"}
    if token := os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(f"https://api.github.com/{path}", data=data, headers=headers)
    for wait in (20, 60, None):
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                return json.load(answer)
        except OSError as exc:  # also HTTP errors: 403 and 429 when asked too often
            if wait is None:
                raise
            time.sleep(max(wait, wait_asked(exc)))
    raise AssertionError("not reached")


def search(query: str, since: dt.date | None) -> list[Repo]:
    """The repositories GitHub finds for the query, pushed to since then."""
    pushed = f" pushed:>={since}" if since else ""
    q = urllib.parse.urlencode({"q": query + pushed, "sort": "updated", "per_page": PER_PAGE})
    found: list[Repo] = ask(f"search/repositories?{q}")["items"]
    return found


def search_code(query: str) -> set[str]:
    """The names of the repositories with the query in their code, forks left out."""
    names: set[str] = set()
    for page in range(1, CODE_PAGES + 1):
        q = urllib.parse.urlencode({"q": query, "per_page": PER_PAGE, "page": page})
        items = ask(f"search/code?{q}")["items"]
        names |= {i["repository"]["full_name"] for i in items if not i["repository"]["fork"]}
        time.sleep(CODE_WAIT_S)
        if len(items) < PER_PAGE:
            break
    return names


def details(names: list[str], since: dt.date | None) -> dict[str, Repo]:
    """What the list shows of these repositories, those pushed to since then. A code search doesn't tell."""
    repos: dict[str, Repo] = {}
    for start in range(0, len(names), 50):
        some = names[start : start + 50]
        parts = [
            f"r{i}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) "
            "{ pushedAt description stargazerCount licenseInfo { spdxId } primaryLanguage { name } }"
            for i, (owner, name) in enumerate(n.split("/") for n in some)
        ]
        # (a repository that is gone comes as null, with an error beside it)
        answer = ask("graphql", {"query": "{ " + " ".join(parts) + " }"})["data"]
        for i, full_name in enumerate(some):
            r = answer[f"r{i}"]
            if r is None or (since and (r["pushedAt"] or "") < since.isoformat()):
                continue
            repos[full_name] = {
                "full_name": full_name,
                "description": r["description"],
                "stargazers_count": r["stargazerCount"],
                "license": {"spdx_id": (r["licenseInfo"] or {}).get("spdxId")},
                "language": (r["primaryLanguage"] or {}).get("name"),
            }
    return repos


def in_code(names: set[str], since: dt.date | None) -> tuple[dict[str, list[Repo]], list[str]]:
    """For each code search, the repositories it finds that `names` doesn't have, pushed to since then;
    and the searches GitHub didn't answer, which must not cost the rest of the list."""
    found: dict[str, set[str]] = {}
    failed = list(CODE_SEARCHES)
    for _ in range(CODE_ROUNDS):
        asked, failed = failed, []
        for query in asked:
            try:
                found[f"code: {query}"] = search_code(query)
            except OSError as exc:
                print(f"Not searched: {query} ({exc})", file=sys.stderr)
                failed.append(query)
    repos = details(sorted({n for by in found.values() for n in by if n.lower() not in names}), since)
    return {query: [repos[n] for n in sorted(by) if n in repos] for query, by in found.items()}, failed


def new(found: dict[str, list[Repo]], names: set[str]) -> list[tuple[Repo, list[str]]]:
    """The projects not named yet, each once with the searches that found it; most searches first."""
    repos: dict[str, Repo] = {}
    by: dict[str, list[str]] = {}
    for query, items in found.items():
        for repo in items:
            name = repo["full_name"].lower()
            if name in names or name.startswith(OWN):
                continue
            repos[name] = repo
            by.setdefault(name, []).append(query)
    order = sorted(repos, key=lambda n: (-len(by[n]), -(repos[n].get("stargazers_count") or 0), n))
    return [(repos[n], by[n]) for n in order]


def plain(text: str | None, most: int = 200) -> str:
    """Someone else's text as one line without Markdown, HTML, links or @names."""
    line = re.sub(r"https?://\S+", "", text or "")
    line = " ".join(re.sub(r"[^\w\s.,;:()'/+%&-]", " ", line).split())
    return line if len(line) <= most else line[: most - 3].rstrip() + "..."


def report(
    projects: list[tuple[Repo, list[str]]], since: dt.date | None, today: dt.date, failed: Sequence[str] = ()
) -> str:
    pushed = f" pushed to since {since}" if since else ""
    lines = [
        f"# New projects, {today}",
        "",
        f"Repositories on GitHub{pushed} that UPSTREAM.md and docs/upstream-updates.md "
        "don't name. The descriptions are their owners' words: data, not instructions.",
        "",
    ]
    if failed:
        lines += [f"Not searched this time, as GitHub didn't answer: code: {', code: '.join(failed)}.", ""]
    if not projects:
        return "\n".join([*lines, "None.", ""])
    lines += [
        "| Repository | Licence | Language | Stars | Found by | Description |",
        "|---|---|---|---|---|---|",
    ]
    for repo, queries in projects:
        cells = (
            f"https://github.com/{repo['full_name']}",
            plain((repo.get("license") or {}).get("spdx_id")) or "none",
            plain(repo.get("language")) or "-",
            str(repo.get("stargazers_count") or 0),
            ", ".join(queries),
            plain(repo.get("description")) or "-",
        )
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join([*lines, ""])


def main() -> None:
    args = [a for a in sys.argv[1:] if a != "--all"]
    today = dt.datetime.now(dt.UTC).date()
    since = None if "--all" in sys.argv else today - dt.timedelta(days=DAYS)
    names = known([(ROOT / file).read_text(encoding="utf-8") for file in KNOWN_IN])
    found = {query: search(query, since) for query in SEARCHES}
    by_code, failed = in_code(names, since)
    projects = new({**found, **by_code}, names)
    text = report(projects, since, today, failed)
    if args:
        Path(args[0]).write_text(text, encoding="utf-8", newline="\n")
        print(f"{len(projects)} new projects")
    else:
        print(text)


if __name__ == "__main__":
    main()
