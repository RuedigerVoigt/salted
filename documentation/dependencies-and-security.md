# Dependencies and Security

## Runtime Dependencies

| Package | Purpose |
|---|---|
| [aiohttp](https://docs.aiohttp.org/) | Async HTTP client used to send HEAD/GET requests when checking links. **Requires 3.14.5 or later:** salted keeps aiohttp's default cookie jar for the whole run, and only 3.14.4 added limits to the cookies a response can set and to the `Cookie` headers sent back, so a checked server could otherwise make salted store and send unbounded cookie data. |
| [aiodns](https://github.com/saghul/aiodns) | Async DNS resolver, required by aiohttp for non-blocking hostname lookups |
| [beautifulsoup4](https://www.crummy.com/software/BeautifulSoup/) | Parses HTML files to extract hyperlinks from `<a href>` tags |
| [Jinja2](https://jinja.palletsprojects.com/) | Template engine for rendering check results (CLI and Markdown output) |
| [tqdm](https://tqdm.github.io/) | Displays progress bars during link checking |
| [userprovided](https://github.com/RuedigerVoigt/userprovided) | URL normalization and validation to deduplicate links before checking; the SSRF guard that keeps salted from requesting private, loopback and link-local addresses; e-mail address and parameter validation. **Requires 3.1.0 or later:** versions before 3.0.1 accepted hosts containing whitespace, a backslash or percent-encoding, so `http://%31%32%37.0.0.1/` passed the SSRF guard and was requested, although browsers read it as 127.0.0.1. 3.1.0 also catches internal hosts written with fullwidth digits (`http://１２７.0.0.1/`), `http://0x/` (0.0.0.0), and bracketed hosts that are no IPv6 address (`http://[v1.x]/`). |
| [compatibility](https://github.com/RuedigerVoigt/compatibility) | Checks that the running Python version meets requirements at startup |

SALTED uses Python's built-in `sqlite3` module for the cache — no additional database library is required.

## Optional Dependencies

Neither is installed by `pip install salted`. They differ in kind: one only makes salted faster, the other decides whether a file format can be read at all.

| Package | Extra | Purpose |
|---|---|---|
| [lxml](https://lxml.de/) | `salted[lxml]` | High-performance HTML parsing backend for BeautifulSoup — faster and more lenient with malformed HTML than the built-in `html.parser`. **Has a fallback:** without it salted uses `html.parser` and everything still works. The floor is `>=6.2.1`. Its binary wheels bundle libxml2 and libxslt with backported security fixes, which matters here because libxml2 does the HTML parsing. It also includes the fixes for GHSA-23p9-v872-36p9, GHSA-59qx-3jjv-x996 (completed in 6.2.1) and GHSA-27mw-m39x-fm32, which affect `xmlfile`, `iterparse()` and the SAX/pull parsers that salted does not call, and the earlier fixes for CVE-2026-41066 (XXE in `iterparse`/`ETCompatXMLParser`) and LP#2165901 (external parameter entities parsed despite `resolve_entities='internal'`). |
| [pybtex](https://pybtex.org/) | `salted[bibtex]` | Parses BibTeX files to extract URL and DOI fields. **Has no fallback:** without it a `.bib` file cannot be read at all. |

`pip install "salted[all]"` installs both. Keep the double quotes: zsh (the default shell on macOS) reads the brackets as a filename pattern and aborts before pip runs.

Because `pybtex` is optional, its own dependencies — `latexcodec` and `PyYAML` — are no longer part of a default install either.

### What happens without `pybtex`

A missing BibTeX dependency is never silent, because an unchecked file that is reported as fine would hide dead links in exactly the pipeline meant to catch them:

* A `.bib` file named directly with `-i` stops the run with `MissingOptionalDependencyError`, naming the install command. On the command line this is reported as a plain error message and exit code 1, without a traceback.
* A `.bib` file found while scanning a folder does not abort the run — the other files are still checked — but it is listed in the report's FILE ACCESS ERRORS section and counted as unchecked.
* With `--raise_for_dead_links`, unchecked `.bib` files fail the run even when every URL that *was* checked is fine. This is not special-cased for BibTeX: any file salted could not read fails such a run.

## Dependency Graph

[Dependency Graph](dependency-graph.md)