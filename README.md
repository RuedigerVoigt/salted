# SALTED — Python Link Checker for HTML, Markdown, TeX & BibTeX

![Supported Python Versions](https://img.shields.io/pypi/pyversions/salted)
![Last commit](https://img.shields.io/github/last-commit/RuedigerVoigt/salted)
![pypi version](https://img.shields.io/pypi/v/salted)
[![Downloads](https://pepy.tech/badge/salted)](https://pepy.tech/project/salted)
[![Coverage](https://img.shields.io/badge/coverage-100%25-brightgreen)](https://www.ruediger-voigt.eu/coverage/salted/index.html)

<p align="center">
  <img src="https://github.com/RuedigerVoigt/salted/raw/2eeda4eaaa20cd5c18e6f3202b213638fcbe8056/documentation/salted-v2-logo.png" alt="Salted v2 logo" width="380">
</p>

SALTED is a fast, async Python link checker for HTML, Markdown, TeX, and BibTeX files. It detects broken hyperlinks, uses a local cache to avoid rechecking. It is a command line application and integrates into CI/CD pipelines. It can be run on Windows, Linux and Mac.

It was developed to check hyperlinks in scientific works (Markdown, TeX) as broken links are seen as sloppy. It can also scan HTML files because dead hyperlinks are bad for user experience and will hurt SEO. It is designed to be run automatically (for example in a quality control pipelines). Speed is an explicit design goal. SALTED is short for "Smart, Asynchronous Link Tester with Database backend".

Key advantages of this application:
* *It is smart.*
    * Salted uses a configurable cache. If your check found some broken links and you fixed them within the cache lifetime (default: 24h), then the next run will only check the changed links.
    * It normalizes URLs. Because `https://www.example.com/index.html#one` and `https://www.example.com/index.html#two` point to the same page, only one check is performed.
* *It is fast.*
    * Some linkcheckers work in a linear way - one link after another. Salted spawns many async workers (asyncio coroutines, not threads) that work concurrently and free up resources while waiting on a server's response.
    * Salted is very fast and can check dozens of links *per second* (depending on your connection).
* *Salted can be used stand-alone or in a CI pipeline / within GitHub actions.*
     * The result can be written to standard out / the command line or to a file.
     * It can raise an exception in case it found broken links.
     * You can use salted as a library or as a command line script.
* *Results can be styled using Jinja2 templates.*
     * Two default templates (for the command line and for Markdown) are available.
     * You can use your own templates. 
* *Tools and AI agents can read the results.*
     * `--report_format json` writes a versioned JSON report with a [published schema](documentation/json-report.md): every finding with its file, the link, and why it fails — so a CI step or an AI coding agent can fix broken links directly.

## Example

All files you want to check have to be in one directory. Subdirectories will be crawled. Assuming the files you want to check are located in the "homepage" folder.

Open the command line:
```
cd /folder_above_homepage
salted -i ./homepage/
```
*Alternatively* open a Python shell:
```python
import logging
import salted
logging.basicConfig(level=logging.INFO)

linkcheck = salted.Salted()
linkcheck.check('./homepage/')
```
Two runs in a row (i.e. one full check and one using the cache):
![SALTED link checker running two passes: first full check, then cache hit](https://github.com/RuedigerVoigt/salted/raw/2eeda4eaaa20cd5c18e6f3202b213638fcbe8056/documentation/salted-2.1.0.gif)

Salted automatically recognizes supported file formats by their extension (i.e. `htm`, `html`, `md`, `tex`, and `bib`).

Already have a list of URLs? Run `salted -i urls.txt` with one HTTP or HTTPS URL per line. Blank lines and lines starting with `#` are ignored. Salted warns about invalid entries and skips them. To check a folder of lists, use `salted -i ./lists/ --file_types txt`. Ordinary folder scans leave text files alone.

Single files and whole folders can be left out of the scan with `--exclude_paths` (or the `exclude_paths` key under `[FILES]` in a config file):

```bash
salted -i ./homepage/ --exclude_paths "homepage/vendor, homepage/drafts/wip.html"
```

## Installation

Installation is straightforward using pip:

```bash
pip install salted
```

*The installation via pip / pip3 install the library salted AND registers it as a command line script in the path. So you can just call salted in the terminal.*

### Optional extras

Two features are not part of the default install, so you do not carry dependencies you never use:

```bash
pip install "salted[bibtex]"   # check .bib files (adds pybtex)
pip install "salted[lxml]"     # faster HTML parsing (adds lxml)
pip install "salted[all]"      # both
```

*The quotes matter: zsh — the default shell on macOS — reads the square brackets as a filename pattern and aborts with `no matches found` before pip ever runs. Double quotes work in every shell, including the Windows command prompt.*

* **`bibtex`** is *required* to check `.bib` files. Without it salted cannot read them at all: a `.bib` file named directly with `-i` stops the run with a message naming this command, and one merely found while scanning a folder is listed in the report as not checked — it never counts as "fine". With `--raise_for_dead_links` an unchecked `.bib` file fails the run, so a CI pipeline cannot silently stop checking your bibliography.
* **`lxml`** is only an optimization. Without it salted falls back to Python's built-in `html.parser`; everything still works, just slower and less tolerant of malformed HTML.

## Supported File Formats

SALTED does support the following file-formats:

* **HTML** :
  * Standard hyperlinks / anchors are checked.
  * Internal links (relative paths like `../about/index.html`, root-relative paths like `/contact.html`, and fragments like `#section` or `page.html#intro`) are resolved on disk and verified to exist. Fragments must match an `id` (or `<a name>`) in the target HTML file. Disable with `--no-check_internal_links`. For security, targets resolving outside the checked folder are never probed — they are listed as "not checked".
  * Salted does not yet check `src` attributes of pictures.
  * Mailto links are parsed and listed in the report with basic format validation (no DNS lookup or delivery check).
* **Markdown** (CommonMark, GitHub Flavored Markdown and Pandoc):
  * Inline links and images: `[text](url)`, `![alt](url)`, also with the target in angle brackets (`[text](<url>)`). Targets are read as a renderer reads them: backslash escapes (`\(`) and character references (`&amp;`) are decoded.
  * Reference links: the URL of `[text][label]`, `[label][]` and `[label]` is taken from its definition `[label]: url`.
  * Autolinks: `<https://...>`, and `<user@example.com>`, which is listed with the mailto links.
  * Bare URLs in running text (`https://...`, `www....`), following GitHub's rules for extended autolinks. salted checks them in every Markdown file, although Pandoc only turns them into links with its `autolink_bare_uris` extension.
  * HTML anchors (`<a href="...">`) written into Markdown.
  * Links in fenced code blocks and in `code spans` are skipped, as they are examples rather than links. So are links in HTML comments (`<!-- ... -->`), which are not rendered.
  * Relative links to other files are not checked: Markdown is usually converted before it is published, so they do not point to files on disk.
  * Not recognized yet: indented code blocks, so links in them are checked.
* **TeX** : salted recognizes `\url{url}` as well as `\href{url}{text}`, but the hyperref option `baseurl` is ignored.
* **BibTeX** : URL fields are checked like any other link. DOI fields are checked for the form of a DOI (no network request); a DOI written as `doi:…` or as an old `http://dx.doi.org/…` link is listed with the recommended `https://doi.org/…` form. A DOI that a working `https://doi.org/…` link in your documents points to counts as confirmed. BibTeX files are included when using `--file_types tex` or `--file_types supported`. **Requires the `bibtex` extra** (`pip install "salted[bibtex]"`) — see [Optional extras](#optional-extras). Without it a `.bib` file is never silently skipped: naming one with `-i` stops the run, and one found while scanning a folder is reported as not checked and fails a `--raise_for_dead_links` run.
* **Microsoft Word**: is not directly supported, but you can convert Word to markdown which is supported.


## Further Documentation


* [Running salted from the command line](documentation/running-salted-from-the-cli.md)
* [Using salted as a Python library](documentation/using-salted-as-a-python-library.md)
* [Use a config file](documentation/use-a-config-file.md)
* [Style the output and write to files](documentation/style-salted-output.md)
* [JSON report for tools and AI agents](documentation/json-report.md)
* [Handling problematic servers](documentation/handling-problematic-servers.md)
* [Dependencies and Security](documentation/dependencies-and-security.md)
* [Changelog](CHANGELOG.md)
