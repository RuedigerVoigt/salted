#!/usr/bin/python3

"""
Input Handler for salted
~~~~~~~~~~~~~~~~~~~~~
Source: https://github.com/RuedigerVoigt/salted
(c) 2020-2026 Rüdiger Voigt and contributors
Released under the Apache License 2.0
"""

import logging
import pathlib
import sys
import urllib.parse
from collections import Counter

import userprovided
import userprovided.mail as mail_check
from tqdm.asyncio import tqdm  # type: ignore

from salted import database_io, doi_format, internal_link_check, parser

logger = logging.getLogger(__name__)


class InputHandler:
    """Read files and extract the hyperlinks inside them."""

    def __init__(self,
                 db: database_io.DatabaseIO,
                 quiet: bool = False,
                 max_file_size_mb: int = 20,
                 internal_checker: internal_link_check.InternalLinkCheck | None = None):
        """Initialize the InputHandler.

        Args:
            db: Database I/O handler for storing found links and errors.
            quiet: If True, suppress progress messages.
            max_file_size_mb: Maximum file size in megabytes to process.
                Files exceeding this limit are skipped. Default: 20 MB.
            internal_checker: Checker for internal links found in HTML
                files. If None, internal links are counted as unsupported
                and skipped.
        """
        self.db = db
        self.quiet = quiet
        self.max_file_size_mb = max_file_size_mb
        self.internal_checker = internal_checker
        self.cnt: Counter = Counter()
        self.parser = parser.Parser()

        # Map a file suffix to the name of the parser method that extracts
        # its URLs. Names (not bound methods) are stored so the method is
        # resolved on self.parser at call time. BibTeX (also returns DOIs)
        # and plain URL lists (no document parser) are handled separately.
        self._url_extractors = {
            ".htm": "extract_links_from_html",
            ".html": "extract_links_from_html",
            ".md": "extract_links_from_markdown",
            ".tex": "extract_links_from_tex",
        }

    def read_file_content(self,
                          path_to_file: pathlib.Path) -> str | None:
        """Return the file content or log an error if file cannot be accessed.

        Args:
            path_to_file: Path to the file to read.

        Returns:
            File content as a string, or None if the file could not be read.
        """
        content: str | None = None
        try:
            size_bytes = path_to_file.stat().st_size
            limit_bytes = self.max_file_size_mb * 1024 * 1024
            if size_bytes > limit_bytes:
                size_mb = size_bytes / (1024 * 1024)
                self.db.log_file_access_error(
                    database_io.storable_path(path_to_file),
                    f'file too large ({size_mb:.1f} MB, limit {self.max_file_size_mb} MB)')
                return None
            try:
                with open(path_to_file, encoding='utf-8') as code:
                    content = code.read()
            except UnicodeDecodeError:
                logger.warning("File %s is not UTF-8, retrying with latin-1", path_to_file)
                with open(path_to_file, encoding='latin-1') as code:
                    content = code.read()
        except FileNotFoundError:
            self.db.log_file_access_error(
                database_io.storable_path(path_to_file), 'file not found')
        except PermissionError:
            self.db.log_file_access_error(
                database_io.storable_path(path_to_file), 'permission error')
        except TimeoutError:
            self.db.log_file_access_error(
                database_io.storable_path(path_to_file), 'system timeout')
        except BlockingIOError:
            self.db.log_file_access_error(
                database_io.storable_path(path_to_file), 'blocking IO')
        except Exception as unexpected:  # pylint: disable=W0703
            self.db.log_file_access_error(
                database_io.storable_path(path_to_file), str(unexpected))
        return content

    def _handle_internal_link(self,
                              file_path: pathlib.Path,
                              url: str,
                              linktext: str,
                              base_href: str | None = None) -> bool:
        """Check an internal link candidate against the local filesystem.

        Internal links are only resolved for HTML sources: Markdown and
        TeX documents are typically transformed before publication, so
        their relative links do not map to files on disk.

        Args:
            file_path: The file the link was found in.
            url: The link target as the parser read it from the document.
            linktext: The link's text content.
            base_href: The document's <base href>, if it sets one.

        Returns:
            True if the link was handled as an internal link (whatever
            the check result), False if it is not an internal candidate.
        """
        if (not self.internal_checker
                or file_path.suffix.lower() not in ('.htm', '.html')
                or not internal_link_check.InternalLinkCheck.is_internal_link(url)):
            return False
        finding = self.internal_checker.check_link(file_path, url, base_href)
        if finding is not None:
            self.db.log_internal_link_finding(
                database_io.storable_path(file_path), url, linktext,
                reason=finding[0], is_error=finding[1])
        return True

    @staticmethod
    def _normalize(url: str) -> str | None:
        """Return the form of url to request, or None if it is malformed.

        Only changes that cannot lead to another resource are made: scheme
        and host in lower case, no default port, credentials or fragment.
        Path and query stay as written. normalize_url also collapses '//'
        and sorts and prunes the query, but a server may tell those apart.

        Args:
            url: The link target as the parser read it from the document.

        Returns:
            The normalized URL, or None if userprovided rejects it, e.g.
            because it has no host or its port is not a number in range.
        """
        try:
            normalized = userprovided.url.normalize_url(
                url, do_not_change_query_part=True)
        except ValueError:
            return None
        path = urllib.parse.urlsplit(url.strip()).path
        return urllib.parse.urlsplit(normalized)._replace(path=path).geturl()

    @staticmethod
    def _scheme_and_host(url: str) -> tuple[str, str | None]:
        """Return the lower-cased scheme and the host of a link.

        A URL malformed enough that urlsplit rejects it, such as the bad
        IPv6 literal in 'http://[broken', has no host. If it starts with
        http: or https:, that scheme is still returned: the link is then
        queued as malformed, so the report names it and it fails
        --raise_for_dead_links instead of vanishing (userprovided rejects
        it as well). Any other unparseable link gets the scheme ''.

        Args:
            url: The link target as the parser read it from the document.
        """
        try:
            parsed_url = urllib.parse.urlparse(url)
        except ValueError:
            scheme = url.lstrip().partition(':')[0].lower()
            return (scheme if scheme in ('http', 'https') else ''), None
        # .hostname never raises: only .port validates the authority.
        return parsed_url.scheme.lower(), parsed_url.hostname

    def _queue_row(self,
                   file_path: pathlib.Path,
                   url: str,
                   hostname: str | None,
                   linktext: str) -> list:
        """Build the queue entry for a single http(s) link.

        Multiple links may point to the same resource. Normalizing them
        means the target is only tested once. The non-normalized version is
        stored as well: if the link turns out to be broken, that is the
        form shown to the user, as it is closest to what stands in the
        document.

        A link that cannot be normalized (no host, invalid port) cannot be
        requested either. It is queued under its own spelling, so the report
        can name the file it stands in, and logged as an exception, which
        keeps it out of the URLs sent to the network.

        Args:
            file_path: The file the link was found in.
            url: The link target as the parser read it from the document.
            hostname: The link's host, or None if it has none or the link
                cannot be parsed at all.
            linktext: The link's text content.

        Returns:
            The row to insert into the check queue.
        """
        normalized_url = self._normalize(url)
        if normalized_url is None:
            normalized_url = url
            self.db.log_malformed_url(url)
            self.cnt['malformed_urls'] += 1

        return [database_io.storable_path(file_path), hostname, url,
                normalized_url, linktext]

    def handle_found_urls(self,
                          file_path: pathlib.Path,
                          url_list: list,
                          base_href: str | None = None) -> None:
        """Extract all hyperlinks from url_list and add them to the test queue.

        Normalizes URLs to eliminate duplicates before adding to queue.

        Args:
            file_path: Path to the file where URLs were found.
            url_list: List of [url, linktext] pairs extracted from the file.
            base_href: The <base href> of a HTML file, if it sets one. Its
                internal links are then reported as not verifiable.
        """

        links_found: list = []
        mailto_found: list = []

        for link in url_list:
            url = link[0]
            linktext = link[1]
            # Dispatch on the parsed scheme rather than on how the URL
            # happens to be spelled. RFC 3986 defines schemes as
            # case-insensitive, so 'HTTP://example.com' is a normal URL that
            # a startswith('http') test silently dropped as unsupported.
            # Matching the scheme exactly also stops look-alikes such as
            # 'httpfoo://host' from entering the check queue.
            scheme, hostname = self._scheme_and_host(url)

            if scheme in ('http', 'https'):
                links_found.append(
                    self._queue_row(file_path, url, hostname, linktext))
                self.cnt['links_found'] += 1

            elif scheme == 'mailto':
                addresses = self.parser.extract_mails_from_mailto(url)
                if not addresses:
                    mailto_found.append((database_io.storable_path(file_path), url, '', 0))
                else:
                    for address in addresses:
                        valid = 1 if mail_check.is_email(address) else 0
                        mailto_found.append(
                            (database_io.storable_path(file_path), url, address, valid))
            elif self._handle_internal_link(file_path, url, linktext,
                                            base_href):
                pass
            else:
                # cannot check this kind of link
                self.cnt['unsupported_scheme'] += 1

        # Push the found links once for each file instead for all files
        # at once. The latter would kill performance for large document
        # collections.
        if links_found:
            self.db.save_found_links(links_found)
        if mailto_found:
            self.db.save_mailto_links(mailto_found)
        self.db.log_outdated_doi_links(self._outdated_doi_links(links_found))

    @staticmethod
    def _outdated_doi_links(links_found: list) -> list:
        """Pick the DOI links written as http:// or with dx.doi.org.

        They are checked like any other link. This only records them, so
        the report can suggest the https://doi.org/ form.

        Args:
            links_found: Queue rows as built by _queue_row.

        Returns:
            List of tuples (filePath, found, recommended, description).
        """
        outdated = []
        for file_path, _, url, _, linktext in links_found:
            recommended = doi_format.recommended_link(url)
            if recommended:
                outdated.append((file_path, url, recommended, linktext))
        return outdated

    def handle_found_dois(self,
                          file_path: pathlib.Path,
                          doi_list: list) -> None:
        """Check the format of DOIs and save them to the database.

        Only the form of a DOI is checked, without network access. A DOI
        written with a 'doi:' prefix or as an outdated link is recorded
        with the recommended https://doi.org/ form. Sends DOIs to the
        database in batches for performance.

        Args:
            file_path: Path to the file where DOIs were found.
            doi_list: List of [doi, text] pairs extracted from the file,
                text being the BibTeX key and the field name.
        """
        if not doi_list:
            return
        dois_found = []
        outdated = []
        for value, description in doi_list:
            field = doi_format.parse_doi_field(value)
            dois_found.append(
                (database_io.storable_path(file_path), field.doi, description,
                 int(field.well_formed)))
            if field.well_formed and field.outdated:
                outdated.append((database_io.storable_path(file_path), value.strip(),
                                 doi_format.RECOMMENDED_PREFIX + field.doi,
                                 description))
        # In case of a bibliography that can be a very long list.
        # So feed it to sqlite in little pieces
        step = 50
        for first in range(0, len(dois_found), step):
            self.db.save_found_dois(dois_found[first:first + step])
        self.db.log_outdated_doi_links(outdated)

    def _read_url_list(self,
                       file_path: pathlib.Path,
                       content: str) -> list[tuple[str, str]]:
        """Read one HTTP(S) URL per line, skipping comments and empty lines.

        Args:
            file_path: Path to show in warnings. Do not log the line itself:
                an invalid entry need not be a URL or safe to print.
            content: Text of the URL list, optionally with a UTF-8 BOM.

        Returns:
            URL and line label pairs for the normal link queue.
        """
        entries = []
        for number, line in enumerate(content.removeprefix('\ufeff').splitlines(), 1):
            url = line.strip()
            if not url or url.startswith('#'):
                continue
            if (url.partition(':')[0].lower() not in ('http', 'https')
                    or ' ' in url or not url.isprintable()
                    or self._normalize(url) is None):
                logger.warning('%s:%d: expected one HTTP(S) URL, skipping line',
                               file_path, number)
                continue
            entries.append((url, f'Line {number}'))
        return entries

    def _extract_links_and_dois(self,
                                file_path: pathlib.Path,
                                content: str) -> tuple[list | None, list | None]:
        """Extract URLs (and DOIs for BibTeX) from one file's content.

        Dispatches on the file suffix via self._url_extractors. Every
        supported format yields a URL list; only BibTeX additionally yields
        a DOI list and is handled separately because it can fail to parse.

        Args:
            file_path: Path to the file being scanned (used for the suffix
                and for error messages).
            content: The file's text content.

        Returns:
            A (url_list, doi_list) tuple. doi_list is None for every format
            except BibTeX, and is also None when a BibTeX file cannot be
            parsed (the parse error is logged as a file access error).

        Raises:
            RuntimeError: If the suffix has no registered extractor. This
                should never happen because callers pre-filter by supported
                extension.
        """
        # Lowercased because file discovery accepts any spelling of a
        # supported suffix ('.HTML', '.Md'); the dispatch table is keyed in
        # lowercase and would otherwise reject a file that was just found.
        suffix = file_path.suffix.lower()

        if suffix == ".txt":
            return self._read_url_list(file_path, content), None

        if suffix == ".bib":
            # Without pybtex the file cannot be read at all. Skipping it
            # silently would leave its links unchecked while the run still
            # reports success - the worst outcome for a link checker, and
            # invisible in CI. So it is recorded as a file access error and
            # counted, which makes it fail a --raise_for_dead_links run.
            if not parser.PYBTEX_AVAILABLE:
                self.cnt['bib_files_skipped'] += 1
                self.db.log_file_access_error(
                    database_io.storable_path(file_path), parser.MISSING_PYBTEX_MSG)
                return None, None
            try:
                url_list, doi_list = self.parser.extract_links_from_bib(content)
                return url_list, doi_list
            except Exception as e:
                self.db.log_file_access_error(
                    database_io.storable_path(file_path), f'BibTeX parse error: {e}')
                return None, None

        extractor_name = self._url_extractors.get(suffix)
        if extractor_name is None:
            raise RuntimeError('Invalid extension. Should never happen.')
        extractor = getattr(self.parser, extractor_name)
        return extractor(content), None

    def scan_files(self,
                   files_to_check: list[pathlib.Path]) -> None:
        """Scan files for hyperlinks and DOIs.

        Scans each file in the provided list, extracts URLs and DOIs,
        and writes them to the SQLite database.

        Args:
            files_to_check: List of file paths to scan for links.
        """
        if not files_to_check:
            logger.warning('No files to check')
            return None

        # Reset counter as check_links might be used multiple times and this
        # should be per run:
        self.cnt['links_found'] = 0

        if not self.quiet:
            print("Scanning files for links:", file=sys.stderr)
        for file_path in tqdm(files_to_check,
                              disable=self.quiet or not sys.stderr.isatty()):
            content = self.read_file_content(file_path)
            if not content:
                # If for any reason this file could not be read, try the next.
                continue

            url_list, doi_list = self._extract_links_and_dois(file_path, content)

            if url_list:
                base_href = (self.parser.find_base_href(content)
                             if file_path.suffix.lower() in ('.htm', '.html')
                             else None)
                self.handle_found_urls(file_path, url_list, base_href)
            if doi_list:
                self.handle_found_dois(file_path, doi_list)

        # One aggregate warning instead of one per file: a bibliography
        # folder can hold dozens of .bib files and the fix is the same for
        # all of them.
        skipped = self.cnt['bib_files_skipped']
        if skipped:
            logger.warning(
                '%s BibTeX file(s) were NOT checked: %s',
                skipped, parser.MISSING_PYBTEX_MSG)

        return None
