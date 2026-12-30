# Changelog for salted

## Version 2.1.0 (unreleased)

### Breaking changes

* With `--raise_for_dead_links`, a link to a host that does not exist now fails the run. If your documents link to hosts that only exist in your own network, add them to `--ignore_domains`. Placeholders ending in `.example`, `.invalid`, `.localhost` or `.test` do not fail a run, and neither does a DNS server that cannot be reached. In the [JSON report](documentation/json-report.md), such links have the new kind `host_not_found` instead of `exception` (schema 1.1).
* `--file_types` now also applies to a single file named with `-i`. It used to be ignored there. A file of another type is skipped with a warning, and the run succeeds without checking anything. Remove `file_types` from the command or config file if you want such files checked.

### Security

* A `salted-linkcheck.ini` that salted finds in the working directory can no longer set a `searchpath` outside its own folder. It could make salted read files elsewhere and list their links and mail addresses in the report. If your own config does this, pass it with `--config` or set the path with `-i`. [Details](documentation/use-a-config-file.md)
* A symbolic link to a file outside the checked folder is no longer followed. It could bring links and mail addresses from any file you can read into the report. The report lists it under FILE ACCESS ERRORS, which fails a run with `--raise_for_dead_links`. If you link such files on purpose, check a folder that contains both, or add the link to `--exclude_paths`. [Details](documentation/running-salted-from-the-cli.md#symbolic-links)

### Improvements

* Check a plain text list of URLs with `salted -i urls.txt`, or a folder of lists with `--file_types txt`. [Details](documentation/running-salted-from-the-cli.md#checking-a-list-of-urls)

* The report names the reason if no connection was made, such as `Host not found`, `Certificate rejected` or `Connection refused`. All of them used to be `ClientConnectorError`: adapt scripts that search a report for that word. [All reasons](documentation/handling-problematic-servers.md)
* The text and Markdown reports are shorter: sections are set apart by one blank line instead of up to five. Custom templates render as before.
* Checking many links on several domains is faster: links of different domains now take turns. The delay between requests to the same domain (`--domain_delay`) is unchanged.

### Bug fixes

* A path set on the command line was refused if such a config file contained the same path outside its folder.
* Working links were reported as dead if the server answers 404 or 410 to a HEAD request but not to a normal one, as kaggle.com does. A link now only counts as dead if a normal (GET) request fails as well. The same second request is made after the answers 400 and 501.
* If the checked folder contains a file and a symbolic link to it, the file is no longer checked and reported twice.
* A symbolic link that leads to itself aborted the whole run with Python 3.11 and 3.12.
* Links with `//` in the path, or with empty, repeated or unsorted query parameters, were requested in a changed form. On some servers a working link was therefore reported as dead, or a dead one as fine. Path and query are now requested as written.
* A file or folder name that is not valid UTF-8 aborted the whole run. This can happen on Linux with names from old archives that use another encoding such as Latin-1. Such a file is now checked like any other, and the report shows the invalid bytes percent-encoded (`%E9`). Names with accents or other non-English characters in UTF-8 were never affected.

## Version 2.0.0 (2026-12-15)

Salted now also checks the internal links of HTML files, finds many more links in Markdown, can leave out files and folders, and can write its report as JSON for tools and AI agents. It is also safer to run on documents you did not write. Several defaults changed: read the breaking changes before you update a CI pipeline.

### Breaking changes

* **Installation**
  * Python 3.10 is no longer supported. salted runs on Python 3.11 to 3.15.
  * BibTeX support is now an optional extra. To check `.bib` files, install `pip install "salted[bibtex]"`. Without it, a `.bib` file is reported as not checked, never as fine.
* **What fails a run with `--raise_for_dead_links`**
  * The option is now a flag. Replace `--raise_for_dead_links True` with `--raise_for_dead_links`, and `--raise_for_dead_links False` with `--no-raise_for_dead_links`.
  * Internal links in HTML files are checked by default, and a broken one counts as a dead link. Turn this off with `--no-check_internal_links`.
  * Malformed links, malformed DOIs and files that could not be read (including files over 20 MB, see `--max_file_size_mb`) now fail the run, too.
  * HTTP 403 no longer does: it often means that a server blocks bots. Such links are listed under EXCEPTIONS.
* **What is checked**
  * Links to your own machine or a private network (such as `localhost` or `192.168.x`) are no longer requested. They are listed under EXCEPTIONS.
  * DOIs in `.bib` files are no longer looked up at CrossRef, which does not know the DOIs of other agencies such as arXiv or Zenodo. Only their form is checked; a lookup for all agencies is planned. Links to doi.org are checked like any other link.
* **Reports and cache**
  * Progress messages go to stderr, so stdout carries only the report.
  * Reports show file paths relative to the checked folder instead of absolute paths. With `base_url` they show URLs as before.
  * Custom templates: the file name must end in `.jinja` and must not be the name of a built-in template, and values are now HTML-escaped. [How to adapt a template](documentation/style-salted-output.md)
  * salted refuses to overwrite a file it reads with the report or the cache. If you write a report into the checked folder, add it to `exclude_paths`.
  * An existing `cache_file` that is damaged or no salted cache is refused instead of replaced. Caches of earlier versions still work.
* **Config file**
  * A `salted-linkcheck.ini` that salted finds in the working directory may only name paths inside its own folder. Pass the file with `--config` to lift this restriction. [Details](documentation/use-a-config-file.md)
  * Invalid settings and an unreadable config file stop the run before any link is checked. Some were silently ignored before. Library users: config file errors are now a `ConfigFileError`.

### New features

* **JSON report**: `--report_format json` writes the results in a versioned format with a published schema. [JSON report](documentation/json-report.md)
* **Internal links in HTML files** are checked against the files on disk, including `#fragments`. Nothing outside the checked folder is accessed.
* **Excluding files and folders**: `--exclude_paths "site/vendor, site/drafts/wip.html"`. [Details](documentation/running-salted-from-the-cli.md#excluding-files-and-folders)
* **Markdown**: reference links, bare URLs, HTML anchors, targets in angle brackets and images inside links are now checked. Links in code and in HTML comments are skipped. Escaped characters in link targets are read as a renderer reads them.
* **DOIs**: outdated forms such as `http://dx.doi.org/…` are listed with the recommended `https://doi.org/…` link. This never fails a run.
* **Mailto links** are listed in the report, with a check of the address format.
* **Clickable URLs** in the terminal report, also for URLs containing parentheses.
* **New options**: `--config` (use another config file), `--ignore_domains`, `--max_file_size_mb`, `--quiet` and `--version`.
* **Faster HTML parsing** with the optional extra `salted[lxml]`. `salted[all]` installs both extras.

### Security

* Redirects are checked as well before salted follows them, so a server cannot send it to an internal address.
* A checked document can no longer manipulate the report: control characters are removed, and the Markdown report escapes markup.
* Templates run in a sandbox. Together with the new limits for config files and template names, this keeps a checked folder from running code or reading and writing files elsewhere on your system.
* The cache file only contains URLs and DOIs. It used to include local file paths and link texts as well.
* A crafted `.tex` file can no longer stall a check for hours.
* Higher minimum versions of `aiohttp`, `lxml` and `userprovided` bring security fixes. [Reasons for each](documentation/dependencies-and-security.md)
* Releases are built with pinned, hash-checked tools, separately from the step that can publish to PyPI.

### Bug fixes

* **Links that were missed or misread**
  * Files with an uppercase extension (`INDEX.HTML`) and links with an uppercase scheme (`HTTP://`) were skipped.
  * Markdown links were cut off at the first closing parenthesis in the URL.
  * In TeX, an `\href` with options (`\href[…]{…}{…}`) was lost if another one followed on the same line.
  * A single malformed link, for example with an invalid port, aborted the whole run.
  * Links that caused an unexpected error were missing from the report.
  * Files are now read as UTF-8, with Latin-1 as fallback, on every operating system.
  * A folder named like a document (`archive.html/`) was reported as an unreadable file.
* **Settings**
  * `--file_types` had no effect when checking a folder.
  * In a config file, browser presets (`user_agent = chrome`) were sent literally, and the command line tool ignored `template_name`.
  * Config files with a `%` in a value or saved with a UTF-8 byte-order mark were rejected.
  * `base_url` mishandled a trailing slash, the value `None` and, on Windows, subfolders.
  * `--dont_check_again_within_hours 0` was ignored; it now forces a recheck. `num_workers = 0` made salted hang; it is now rejected.
  * Settings assigned as attributes in Python are now validated like all others.
* **Running salted**
  * The cache is now also saved when dead links fail the run, and an interrupted write no longer destroys it. Running without a cache no longer crashes.
  * A report with characters the console cannot show no longer crashes salted.
  * Expected problems, such as dead links or a wrong path, end with a message instead of a Python traceback.
  * The statistics counted links answered from the cache incorrectly.
  * The browser presets claim current versions (Chrome 159, Edge 159, Firefox 162, Safari 27).
  * Importing salted no longer changes the logging setup of your program.

### Internal

* ruff replaces flake8, and building salted requires `poetry-core` 2.5 or later.

## Version 1.0.1 (2025-11-04)

* Bug Fixes:
  * Fix `python -m salted` not working - module was missing entry point that calls the CLI
  * Fix path handling bug where trailing backslashes in quoted paths (e.g., `"C:\path\"`) caused the closing quote to be included in the path, resulting in FileNotFoundError
  * Check this behavior with new tests.
* Improvements:
  * Add feedback message when cached URLs/DOIs can be skipped to speed up tests (e.g., "Skipped 238 cached URLs (still valid in cache)")

## Version 1.0.0 (2025-11-03)

* Supported Python versions:
  * Drop support for Python 3.8 and 3.9 (EOL).
  * Add support for Python 3.10 to 3.14.
* New features:
  * [Presets for custom user agents](https://github.com/RuedigerVoigt/salted#handling-problematic-servers).
  * [Per-domain rate limiting](https://github.com/RuedigerVoigt/salted#parameters--initializing) - enforces configurable delay between requests to the same domain (default: 250ms). Prevents hammering servers and reduces rate limit errors.
  * React on missing configfile.
* Build system / packaging improvements:
  * Migrate from legacy `setup.py` to modern `pyproject.toml` packaging standard.
  * Migrate pytest configuration from `pytest.ini` to `pyproject.toml`.
  * Switch to [poetry](https://python-poetry.org/).
* Quality:
  * Ensure with an automatic workflow that coverage is 95% or higher.
  * Convert all docstrings to Google style.
* Dependency updates:
  * Update versions of dependencies to ensure compatibility with Python 3.14.
  * Update [userprovided](https://github.com/RuedigerVoigt/userprovided) from 2.0.0 to 2.1.0 (adds `extract_domain()` function).
  * Remove unused `sqlalchemy` dependency - salted uses Python's built-in `sqlite3` module.
* Security:
  * Run pip-audit with every push to the repository and with all pull requests.



## Version 0.7.2 beta (2021-07-22)

* New features:
  * New command line parameter `ignore_urls` (same command in the `BEHAVIOR` section of a configfile). Accepts URLs (in the form of comma separated string), that will not be checked. This is useful as some websites always return an error code if you do not use a browser.

## Version 0.7.1 beta (2021-07-20)

* Bugfix: If called via the CLI without a searchpath, the searchpath now correctly defaults to the current working directory.
* Tests for Python 3.10 now run with Beta 4 instead of Beta 3.

## Version 0.7.0 beta (2021-07-16)

* New features:
  * **Salted can be called within a Python script as a library, or as a standalone script via the command line! Both ways support using a configuration file.**
  * Check a specific file instead of all supported files within a folder.
  * Markdown reports now contain links (instead of bare URLs).
* **BREAKING CHANGES:**
  *  The function `check_links()` has been renamed to `check`  and the parameter `path_to_base_folder` is now named `searchpath`.
  * If a configfile is present, it overwrites the default settings. however, if salted is used standalone via the command line interface (CLI), arguments on the CLI overwrite the corresponding values in a config file.
  * Salted uses head requests as a fast and light query type to check an URL. Some servers do not like head requests. Therefore, salted tried a full request each time a head requests did return an error. This behavior has been tested using a large collection of URLs. In this collection 607 URls answered a head request with an error code. Only in 5 cases a follow up with a full requests yielded a different result. In the face of this insignificant effect, the functionality for doing a second (full) request has been removed.
* New dependencies:
  * Updated versions of multiple dependencies.
  * Added the [`pybtext`](https://pypi.org/project/pybtex/) as a dependency to parse BibTeX files. (next release)
  * Added sqlalchemy as a dependency.
* Improved code tests:
    * Automatic tests now also run with `Python 3.10 beta 3`.
    * Although the code is designed to be platform independent, tests now also run in a MacOS and a Windows container to be sure there are no issues.


## Version 0.6.1 beta (January 22, 2021)

* Log file access errors (like missing permissions) and list them in reports.
* Add time stamp to reports.
* New dependency: [`compatibility`](https://github.com/RuedigerVoigt/compatibility) (`>=0.8.0`) is added. This warns you if you use `salted` with an untested or unsupported version of Python. As a sister project of `salted` development is coordinated.

## Version 0.6.0 beta (January 08, 2021)

* Add basic support for checking links in Markdown and LaTeX (.tex) files:
    * Relative ('local') links are not yet supported in any format.
    * Markdown : The pandoc version as well as GitHub flavored markdown are supported.
    * LaTeX : Salted recognizes `\url{url}` as well as `\href{url}{text}`, but the hyperref option `baseurl` is ignored.
* Add some automatic tests with the pytest framework.

## Version 0.5.4 beta (December 18, 2020)

* Salted sets the HTTP header 'User-Agent' to `salted/<version>`. Users can overwrite this by setting a custom user agent.
* Require lxml version >= 4.6.2 (released 2020-11-26) as it fixes a vulnerability *and* works with Python 3.9.