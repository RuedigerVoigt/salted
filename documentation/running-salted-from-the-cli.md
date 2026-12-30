# Running salted from the command line

Once salted is installed with pip, it registers itself as a command line script and is available in your path. So open a command line, switch into the directory you want to check and try:

```bash
# Check documents within this directory and its subdirectories.
# Output result to the command line.
salted -i ./
```

## Checking a list of URLs

Use `salted -i urls.txt` to check a text file directly, for example:

```text
# Documentation
https://example.org/guide#install
https://example.org/reference
```

Use one full HTTP or HTTPS URL per line. Whitespace around each entry, empty lines and lines starting with `#` are ignored. A `#` **inside** a URL is not a comment. Salted warns with the file name and line number and skips invalid entries such as bare domains or relative paths.

When checking a folder, salted ignores `.txt` files by default so that notes and logs are not mistaken for lists. Run `salted -i ./lists/ --file_types txt` to check only URL lists in a folder and its subfolders.

## Command line options

On the command line salted supports all parameters. To get an overview, simply type `salted -h` and it will display this help message with all available options.

```
usage: salted [-h] [--version] [--config <path>] [-i <path>]
              [--file_types {html,markdown,supported,tex,txt}] [-w <num>]
              [--timeout <seconds>] [--raise_for_dead_links | --no-raise_for_dead_links]
              [--check_internal_links | --no-check_internal_links]
              [--user_agent <preset or custom string>]
              [--ignore_urls <str,str,str>] [--ignore_domains <domain,domain>]
              [--exclude_paths <path,path>]
              [--domain_delay <seconds>] [--max_file_size_mb <MB>]
              [--cache_file <path>] [--dont_check_again_within_hours <hours>]
              [--template_searchpath <path to folder>] [--template_name <filename>]
              [--report_format {json,text}]
              [--write_to <path>] [--base_url https://www.example.com] [-q]

Salted is an extremely fast link checker. It works with HTML, Markdown, TeX, BibTeX and plain text URL lists.
It checks external links and - for HTML files - internal links.

options:
  -h, --help            show this help message and exit
  --version             Show the version number and exit.
  --config <path>       Path to an alternative config file (default: salted-linkcheck.ini in the
                        current directory). Raises an error if the specified file does not exist.
  -i, --searchpath <path>
                        File or Folder to check (default: current working directory)
  --file_types {html,markdown,supported,tex,txt}
                        Choose which kind of files will be checked. 'tex' includes BibTeX (.bib) files.
                        Use 'txt' to scan a folder of URL lists (one URL per line). Also applies
                        to a single file named with -i.
  -w, --num_workers <num>
                        The number of workers to use in parallel (default: automatic)
  --timeout <seconds>   Number of seconds to wait for an answer of a server (default: 5, minimum: 1).
  --raise_for_dead_links, --no-raise_for_dead_links
                        Raise an exception if dead links or links to hosts that do not exist are
                        found, or if a file could not be read and its links went unchecked
                        (default: False).
  --user_agent <preset or custom string>
                        User agent to identify itself. Use a preset (chrome, firefox, edge, safari,
                        chrome-mac, chrome-linux) or provide a custom string. (Default: salted / version)
  --check_internal_links, --no-check_internal_links
                        Verify that internal links in HTML files (relative paths, /root-relative
                        paths, #fragments) point to existing files within the checked folder
                        (default: True). Use --no-check_internal_links to skip.
  --ignore_urls <str,str,str>
                        String with URLs that will not be checked. Separate them with commas.
  --ignore_domains <domain,domain>
                        Comma-separated list of hostnames whose URLs will not be checked
                        (e.g. example.com,skip.org). Matching is exact: example.com does not
                        match sub.example.com. Full URLs are accepted and normalized to the hostname.
  --exclude_paths <path,path>
                        Comma-separated list of files and folders that will not be scanned
                        (e.g. drafts,build/vendor.html). Paths are taken literally - either
                        absolute or relative to the current working directory. Wrap a path
                        containing a comma in double quotes.
  --domain_delay <seconds>
                        Minimum delay in seconds between requests to the same domain (default: 0.25).
                        Set to 0 to disable rate limiting.
  --max_file_size_mb <MB>
                        Maximum file size in MB to read. Files larger than this are skipped and logged
                        as errors (default: 20).
  --cache_file <path>   Path to the cache file (default: salted-cache.sqlite3 in the current working directory)
  --dont_check_again_within_hours <hours>
                        Number of hours an already verified URL is considered valid (default: 24).
                        Note: DOIs confirmed by a working doi.org link are cached permanently.
  --template_searchpath <path to folder>
                        Path to *folder* in which the template file can be found.
  --template_name <filename>
                        Name of the template file.
  --report_format {json,text}
                        'text' renders the report template (default); 'json' writes the versioned
                        JSON report for tools and AI agents. With --write_to cli the JSON is the
                        only output on stdout.
  --write_to <path>     Either 'cli' to write to standard out or a path (default: cli)
  --base_url https://www.example.com
                        The file system path to the checked folder is replaced with this URL in template outputs.
  -q, --quiet           Suppress progress messages and bars (they go to stderr). Warnings, errors
                        and the report are still written. Useful for CI logs.

For more information see: https://github.com/RuedigerVoigt/salted

```

## JSON output for tools and AI agents

`--report_format json` writes the results as versioned JSON instead of the text report — for CI tools, dashboards and AI agents that fix broken links:

```bash
salted -i ./docs --report_format json > linkcheck.json
salted -i ./docs --report_format json --write_to linkcheck.json --raise_for_dead_links
```

Progress messages go to stderr, so stdout carries nothing but the JSON. The schema, its versioning rules and the meaning of every field are described in [JSON report for tools and AI agents](json-report.md).

## Excluding files and folders

`-i` / `--searchpath` narrows the check to one folder, but it cannot carve anything out of it. Use `--exclude_paths` for that — an excluded file is not scanned, so the links in it are not checked, and an excluded folder is skipped together with everything below it (salted does not even walk into it). A link from a checked file *into* an excluded file is still verified, including its `#fragment`: excluding `vendor/` does not hide that `vendor/api.html#install` lost its anchor:

```bash
# Leave out a whole folder and a single file:
salted -i ./homepage/ --exclude_paths "homepage/vendor, homepage/drafts/wip.html"
```

Notes:

* Entries are **literal paths**, not glob patterns. `*.min.html` or `**/node_modules` are not (yet) supported: name the folders you want to skip.
* An entry may be an absolute path or a path relative to the directory you called salted from — **not** relative to the searchpath.
* Backslashes are part of the path, so Windows paths can be written as usual: `--exclude_paths "C:\site\vendor"`.
* If a path itself contains a comma, wrap it in double quotes: `--exclude_paths '"C:\my, folder", other'`.
* An entry that matches nothing is not an error, but salted logs a warning — that way a typo does not silently check what you meant to skip.
* This works at the *file* level, unlike `--ignore_urls` and `--ignore_domains`, which still read the file and only skip individual links.

## Symbolic links

The checked folder is a boundary, because its content may come from someone else, for example a repository you cloned:

* A symbolic link to a **file inside** the checked folder is followed. The file is checked once, however many names it has.
* A symbolic link to a **file outside** of it is not followed. The report lists it under FILE ACCESS ERRORS, and it fails a run with `--raise_for_dead_links`, because its links were not checked. If you link such files on purpose, check a folder that contains both, or name the link with `-i`. To leave the link out, add it to `--exclude_paths`.
* A symbolic link to a **folder** is not followed.

## Quiet mode for CI pipelines

salted prints progress messages (number of URLs to check, cache hits, etc.) and progress bars to stderr, the report to stdout. So stdout carries only the report even without `--quiet`: `salted -i ./homepage/ > report.txt` gives a clean file. To keep the progress output out of a CI log as well:

```bash
salted -i ./homepage/ --quiet
# or short form:
salted -i ./homepage/ -q
```

With `--quiet`, the progress messages and bars are suppressed. Warnings and errors, such as an excluded path that does not exist, still appear on stderr, and the report is written as usual.
