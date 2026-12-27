#!/usr/bin/env python3

"""
Automatic Tests for salted - Integration Tests

Integration tests for end-to-end workflows.
Unit tests for individual components are in their respective test files:
- test_parser.py - Parsing logic (regex, extraction)
- test_url_check.py - URL checking logic
- test_cache_reader.py - Cache operations
- test_config_file.py - Configuration handling
- test_database_io.py - Database operations
- etc.

~~~~~~~~~~~~~~~~~~~~~
Source: https://github.com/RuedigerVoigt/salted
(c) 2020-2026: Released under the Apache License 2.0
"""

import contextlib
import os
import pathlib
import sqlite3
import sys
from unittest.mock import AsyncMock, Mock, patch

import aiodns
import aiohttp
import pytest

import salted
from salted import __main__ as salted_main
from salted import err, file_finder, memory_instance

html_example = r"""
<html>
<body>
<h1>Example</h1>
<p><a href="https://www.example.com/">some text</a> bla bla
<a     href="https://2.example.com">another</a>!</p>
</body>
</html>"""

md_example = r"""
bla bla <https://www.example.com> bla bla
[inline-style link](https://www.google.com) bla
[link with title](http://www.example.com/index.php?id=foo "Title for this link")
"""

bibtex_example = r"""
% Encoding: UTF-8

@Article{Doe2021,
author  = {Jon Doe},
journal = {Journal of valid references},
title   = {Some Title},
year    = {2021},
doi     = {invalidDOI},
url     = {https://www.example.com/},
}
"""


# Integration tests focus on end-to-end workflows

# fs is a fixture provided by pyfakefs
def test_file_discovery(fs):
    """Test file discovery with fake filesystem"""
    fs.create_file('/fake/latex.tex')
    fs.create_file('/fake/markdown.md')
    fs.create_file('/fake/hypertext.html')
    fs.create_file('/fake/short.html')
    fs.create_file('/fake/unknown.txt')
    fs.create_file('/fake/fake/foo.tex')
    fs.create_file('/fake/fake/foo.md')
    fs.create_file('/fake/fake/noextension')
    fs.create_file('/fake/fake/foo.htmlandmore')
    fs.create_file('/fake/fake/fake/foo.bib')
    filesearch = file_finder.FileFinder()
    supported_files = filesearch.find_files_by_extensions('/fake')
    assert len(supported_files) == 7
    html_files = filesearch.find_files_by_extensions('/fake', {'.htm', '.html'})
    assert len(html_files) == 2
    md_files = filesearch.find_files_by_extensions('/fake', {'.md'})
    assert len(md_files) == 2
    tex_files = filesearch.find_files_by_extensions('/fake', {'.tex'})
    assert len(tex_files) == 2


def test_create_object():
    """Test basic object creation and error handling"""
    my_check = salted.Salted()
    with pytest.raises(FileNotFoundError):
        my_check.check(searchpath='non_existent.tex')


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock, return_value=200)
def test_actual_run_html(mock_head, tmp_path):
    """End-to-end test with HTML file"""
    d = tmp_path / "htmltest"
    d.mkdir()
    p = d / "test.html"
    p.write_text(html_example)
    my_check = salted.Salted()
    my_check.check(searchpath=(d / "test.html"))


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock, return_value=200)
def test_actual_run_markdown(mock_head, tmp_path):
    """End-to-end test with Markdown file"""
    d = tmp_path / "markdowntest"
    d.mkdir()
    p = d / "test.md"
    p.write_text(md_example)
    my_check = salted.Salted()
    my_check.check(searchpath=(d / "test.md"))


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock, return_value=200)
def test_actual_run_bibtex(mock_head, tmp_path):
    """End-to-end test with BibTeX file.

    'invalidDOI' fails the DOI format check (10.NNNN/suffix). DOIs are
    only checked for format, so the test runs entirely offline.
    """
    d = tmp_path / "bibtextest"
    d.mkdir()
    p = d / "test.bib"
    p.write_text(bibtex_example)
    my_check = salted.Salted()
    my_check.check(searchpath=(d / "test.bib"))


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock, return_value=200)
def test_actual_run_multiple_files(mock_head, tmp_path):
    """End-to-end test with multiple files"""
    d = tmp_path / "multifiletest"
    d.mkdir()
    p = d / "test.html"
    p.write_text(html_example)
    p = d / "test.md"
    p.write_text(md_example)
    my_check = salted.Salted()
    my_check.check(searchpath=(d))


def test_check_unsupported_file_raises(tmp_path):
    """Passing a single unsupported file type raises ValueError."""
    f = tmp_path / "document.xyz"
    f.write_text("hello")
    my_check = salted.Salted()
    with pytest.raises(ValueError):
        my_check.check(searchpath=f)


def test_check_empty_folder_returns_early(tmp_path):
    """An empty folder (no supported files) returns without error."""
    d = tmp_path / "empty"
    d.mkdir()
    my_check = salted.Salted()
    my_check.check(searchpath=d)  # should not raise


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock, return_value=404)
def test_throw_for_dead_link(mock_head, tmp_path):
    """DeadLinksException is raised when raise_for_dead_links is True and a 404 is returned."""
    d = tmp_path / "deadlink"
    d.mkdir()
    p = d / "deadlink.html"
    p.write_text("<a href='https://www.example.com/broken'>Dead Link</a>")
    my_check = salted.Salted()
    my_check.raise_for_dead_links = True
    with pytest.raises(err.DeadLinksException):
        my_check.check(searchpath=(d))


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock, return_value=404)
def test_teardown_runs_when_dead_links_raise(mock_head, tmp_path):
    """The in-memory DB is torn down even when check() raises DeadLinksException.

    Regression test for the leaked sqlite connection (ResourceWarning) on the
    raise path: check() must close the connection via try/finally.
    """
    d = tmp_path / "deadlink_teardown"
    d.mkdir()
    (d / "deadlink.html").write_text(
        "<a href='https://www.example.com/broken'>Dead Link</a>")

    original = memory_instance.MemoryInstance.tear_down_in_memory_db
    calls = []

    def spy(self):
        calls.append(True)
        return original(self)

    my_check = salted.Salted()
    my_check.raise_for_dead_links = True
    with patch.object(memory_instance.MemoryInstance,
                      'tear_down_in_memory_db', spy):
        with pytest.raises(err.DeadLinksException):
            my_check.check(searchpath=d)

    assert calls, "tear_down_in_memory_db was not called on the raise path"


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock, return_value=200)
def test_unreadable_file_fails_the_run(mock_head, tmp_path):
    """A file that could not be read fails --raise_for_dead_links.

    Its links were never checked, so passing the run would hide dead
    links in exactly the pipeline meant to catch them. The oversized
    file stands in for every reason a file is skipped.
    """
    d = tmp_path / "unreadable"
    d.mkdir()
    (d / "fine.html").write_text("<a href='https://www.example.com/'>ok</a>")
    (d / "huge.html").write_text("<html>" + "x" * (2 * 1024 * 1024) + "</html>")

    my_check = salted.Salted()
    my_check.raise_for_dead_links = True
    my_check.max_file_size_mb = 1
    with pytest.raises(err.DeadLinksException) as excinfo:
        my_check.check(searchpath=d)

    message = str(excinfo.value)
    assert 'could not be checked' in message
    # Nothing was dead, so the message must not send anyone hunting for
    # a broken link that does not exist.
    assert 'dead link' not in message


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock, return_value=200)
def test_malformed_links_are_reported_not_fatal(mock_head, tmp_path):
    """Links without a host or with an invalid port must not abort the run.

    userprovided refuses to normalize them. They are listed in the report
    as exceptions, and only the valid link is requested.
    """
    d = tmp_path / "malformed"
    d.mkdir()
    (d / "links.md").write_text(
        "[no host](http://:8080/)\n"
        "[bad port](http://example.com:99999/)\n"
        "[fine](https://www.example.com/)\n")
    report = tmp_path / "report.txt"

    my_check = salted.Salted()
    # A shared cache from other tests would skip the valid link.
    my_check.cache_file = tmp_path / "cache.sqlite3"
    my_check.write_to = report
    my_check.check(searchpath=d)

    assert mock_head.await_count == 1
    assert mock_head.await_args.args[0] == 'https://www.example.com/'
    text = report.read_text(encoding='utf-8')
    assert 'http://:8080/' in text
    assert 'http://example.com:99999/' in text
    assert text.count('Malformed URL - not checked') == 2


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock, return_value=200)
def test_unparseable_link_is_reported_and_fails_the_run(mock_head, tmp_path):
    """A link urlparse rejects (bad IPv6 literal) must not vanish.

    It used to be dropped as an unsupported scheme: the report found
    0 hyperlinks and --raise_for_dead_links passed.
    """
    d = tmp_path / "unparseable"
    d.mkdir()
    (d / "index.html").write_text(
        '<a href="http://[broken">broken</a>\n', encoding='utf-8')
    report = tmp_path / "report.txt"

    my_check = salted.Salted()
    my_check.cache_file = tmp_path / "cache.sqlite3"
    my_check.write_to = report
    my_check.raise_for_dead_links = True
    with pytest.raises(err.DeadLinksException) as excinfo:
        my_check.check(searchpath=d)

    assert 'Found 1 malformed link(s)' in str(excinfo.value)
    mock_head.assert_not_awaited()
    text = report.read_text(encoding='utf-8')
    assert 'http://[broken' in text
    assert 'Malformed URL - not checked' in text


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock, return_value=200)
def test_malformed_link_fails_the_run(mock_head, tmp_path):
    """No client can reach a malformed link, so it fails --raise_for_dead_links."""
    d = tmp_path / "malformed_fail"
    d.mkdir()
    (d / "links.md").write_text(
        "[no host](http://:8080/)\n"
        "[again](http://:8080/)\n"
        "[fine](https://www.example.com/)\n")

    my_check = salted.Salted()
    my_check.cache_file = tmp_path / "cache.sqlite3"
    my_check.raise_for_dead_links = True
    with pytest.raises(err.DeadLinksException) as excinfo:
        my_check.check(searchpath=d)

    message = str(excinfo.value)
    # Counted once per distinct link, like dead links.
    assert 'Found 1 malformed link(s)' in message
    assert 'dead link' not in message


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock, return_value=200)
def test_unreadable_file_passes_without_the_flag(mock_head, tmp_path):
    """Without --raise_for_dead_links an unreadable file only gets reported."""
    d = tmp_path / "unreadable_no_flag"
    d.mkdir()
    (d / "fine.html").write_text("<a href='https://www.example.com/'>ok</a>")
    (d / "huge.html").write_text("<html>" + "x" * (2 * 1024 * 1024) + "</html>")

    my_check = salted.Salted()
    my_check.max_file_size_mb = 1
    my_check.check(searchpath=d)  # should not raise


@pytest.mark.parametrize('dns_code, host, fails', [
    (4, 'gone.com', True),            # the name does not exist
    (4, 'docs.site.example', False),  # a placeholder
    (11, 'gone.com', False),          # no DNS server reachable
])
def test_host_that_does_not_exist_fails_the_run(
        tmp_path, dns_code, host, fails):
    page = tmp_path / 'a.md'
    page.write_text(f'[x](https://{host}/)', encoding='utf-8')
    error = OSError()
    error.__cause__ = aiodns.error.DNSError(dns_code, 'message')
    checker = salted.Salted()
    checker.quiet = True
    checker.cache_file = tmp_path / 'cache.sqlite3'
    checker.write_to = tmp_path / 'report.txt'
    checker.raise_for_dead_links = True

    with patch('salted.url_check.UrlCheck.head_request',
               side_effect=aiohttp.ClientConnectorDNSError(
                   Mock(host=host), error)):
        with (pytest.raises(salted.err.DeadLinksException,
                            match='1 link.s. to hosts that do not exist')
              if fails else contextlib.nullcontext()):
            checker.check(page)
    assert host in checker.write_to.read_text(encoding='utf-8')


def test_failure_message_names_every_reason():
    """The exception is often the only thing read in a CI log."""
    both = salted.Salted._failure_message(2, 1, 0)
    assert 'Found 2 dead link(s)' in both
    assert '1 file(s) could not be checked' in both

    only_dead = salted.Salted._failure_message(3, 0, 0)
    assert 'could not be checked' not in only_dead

    # A .bib skipped for want of pybtex is already part of num_unreadable;
    # it only adds the install hint.
    with_bib = salted.Salted._failure_message(0, 1, 1)
    assert '1 file(s) could not be checked' in with_bib
    assert 'salted[bibtex]' in with_bib

    all_three = salted.Salted._failure_message(2, 1, 0, num_malformed=4)
    assert 'Found 2 dead link(s)' in all_three
    assert 'Found 4 malformed link(s)' in all_three
    assert '1 file(s) could not be checked' in all_three
    assert 'malformed' not in both


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock)
def test_cache_is_written_when_dead_links_raise(mock_head, tmp_path):
    """Valid URLs are cached even when check() raises DeadLinksException.

    Regression test: the cache used to be written only after the
    raise_for_dead_links check, so a failing CI run lost all freshly
    validated URLs and the next run rechecked everything.
    """
    mock_head.side_effect = lambda url: 200 if 'good' in url else 404

    d = tmp_path / "deadlink_cache"
    d.mkdir()
    (d / "links.html").write_text(
        "<a href='https://www.example.com/good'>Fine Link</a>"
        "<a href='https://www.example.com/broken'>Dead Link</a>")
    cache_file = tmp_path / "test-cache.sqlite3"

    my_check = salted.Salted()
    my_check.raise_for_dead_links = True
    my_check.cache_file = cache_file
    with pytest.raises(err.DeadLinksException):
        my_check.check(searchpath=d)

    assert cache_file.exists(), "cache file was not written on the raise path"
    cache = sqlite3.connect(cache_file)
    try:
        rows = cache.execute('SELECT normalizedUrl FROM validUrls;').fetchall()
    finally:
        cache.close()
    cached_urls = {row[0] for row in rows}
    assert 'https://www.example.com/good' in cached_urls
    assert 'https://www.example.com/broken' not in cached_urls


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock,
       return_value=200)
def test_statistics_count_targets_served_from_the_cache(mock_head, tmp_path):
    """A run answered from the cache still reports its targets.

    Regression test: the report took the number of distinct targets from
    the URLs actually requested, so a fully cached run said the links had
    "0 distinct targets" and that "0 of those hyperlinks are fine".
    """
    d = tmp_path / "cached_site"
    d.mkdir()
    # Three hyperlinks, two targets: the fragment is normalized away.
    (d / "links.html").write_text(
        "<a href='https://www.example.com/a'>A</a>"
        "<a href='https://www.example.com/a#part'>A again</a>"
        "<a href='https://www.example.com/b'>B</a>")
    cache_file = tmp_path / "test-cache.sqlite3"

    runs = []

    def capture_statistics(self, statistics, template, write_to):
        runs.append(statistics)

    with patch('salted.report_generator.ReportGenerator.generate_report',
               capture_statistics):
        for _ in range(2):
            my_check = salted.Salted()
            my_check.cache_file = cache_file
            my_check.domain_delay = 0
            my_check.check(searchpath=d)

    first, second = runs
    assert (first['num_links'], first['num_distinct'],
            first['num_cached'], first['num_checked'],
            first['num_fine']) == (3, 2, 0, 2, 2)
    assert (second['num_links'], second['num_distinct'],
            second['num_cached'], second['num_checked'],
            second['num_fine']) == (3, 2, 2, 0, 0)
    assert mock_head.await_count == 2, "the second run sent requests"


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock)
def test_dois_format_checked_and_confirmed_by_doi_org_links(mock_head,
                                                            tmp_path):
    """DOIs are checked for format; a working doi.org link confirms one.

    doi.org answers 302 for a registered DOI (and http:// links with a 301
    to https://). Nothing but the links in the documents is requested.
    """
    mock_head.side_effect = lambda url: 301 if url.startswith('http:') else 302

    d = tmp_path / "doi_site"
    d.mkdir()
    (d / "refs.bib").write_text(
        "@article{linked, title={A}, doi={10.1038/nature14539}}\n"
        "@article{unlinked, title={B}, doi={10.1234/unlinked}}\n"
        "@article{broken, title={C}, doi={11.1234/not-a-doi}}\n"
        "@article{prefixed, title={D}, doi={doi:10.5555/old}}\n",
        encoding='utf-8')
    (d / "page.html").write_text(
        "<a href='https://doi.org/10.1038/NATURE14539'>paper</a>"
        "<a href='http://dx.doi.org/10.5555/old'>old form</a>",
        encoding='utf-8')
    cache_file = tmp_path / "test-cache.sqlite3"

    runs = []

    def capture(self, statistics, template, write_to):
        runs.append({
            'statistics': statistics,
            'malformed': self.generate_malformed_doi_list(),
            'outdated': self.generate_outdated_doi_list()})

    with patch('salted.report_generator.ReportGenerator.generate_report',
               capture):
        for _ in range(2):
            my_check = salted.Salted()
            my_check.cache_file = cache_file
            my_check.domain_delay = 0
            my_check.raise_for_dead_links = True
            with pytest.raises(err.DeadLinksException,
                               match=r'Found 1 malformed DOI\(s\)'):
                my_check.check(searchpath=d)

    for run in runs:
        stats = run['statistics']
        assert (stats['num_dois'], stats['num_malformed_dois'],
                stats['num_confirmed_dois']) == (4, 1, 1)
        assert [m['doi'] for m in run['malformed']] == ['11.1234/not-a-doi']
        assert {(o['found'], o['recommended']) for o in run['outdated']} == {
            ('doi:10.5555/old', 'https://doi.org/10.5555/old'),
            ('http://dx.doi.org/10.5555/old', 'https://doi.org/10.5555/old')}

    requested = [call.args[0] for call in mock_head.await_args_list]
    assert requested.count('https://doi.org/10.1038/NATURE14539') == 1, \
        "the cached doi.org link was requested again"
    assert not any('api.crossref.org' in url for url in requested)


class TestSettingsFailBeforeChecking:
    """A setting that cannot work stops the run before any link is checked.

    The report is rendered and written last. A mistyped template name or an
    output folder that does not exist used to surface only then, after every
    link had been checked, throwing the results away.
    """

    @staticmethod
    def _site(tmp_path):
        """Create a folder with one HTML file holding an external link."""
        d = tmp_path / "site"
        d.mkdir()
        (d / "index.html").write_text(
            "<a href='https://www.example.com/'>link</a>")
        return d

    @staticmethod
    def _assert_fails_early(checker, searchpath, expected):
        """Run check() and assert it raised before any URL was checked."""
        with patch('salted.url_check.UrlCheck.check_urls') as mock_check_urls:
            with pytest.raises(expected) as excinfo:
                checker.check(searchpath=searchpath)
        mock_check_urls.assert_not_called()
        return excinfo.value

    def test_missing_searchpath(self, tmp_path, caplog):
        """Still a FileNotFoundError, so existing callers keep working."""
        missing = tmp_path / "does-not-exist"
        exc = self._assert_fails_early(
            salted.Salted(), missing, err.SearchpathNotFoundError)
        assert isinstance(exc, FileNotFoundError)
        assert isinstance(exc, err.InvalidSettingError)
        assert str(missing) in str(exc)
        # logging.exception() outside an except block printed a bogus
        # "NoneType: None" traceback; the library no longer logs this.
        assert 'NoneType' not in caplog.text

    def test_unsupported_single_file(self, tmp_path):
        """Still a ValueError; the message names the supported formats."""
        f = tmp_path / "document.xyz"
        f.write_text("hello")
        exc = self._assert_fails_early(
            salted.Salted(), f, err.InvalidSettingError)
        assert isinstance(exc, ValueError)
        assert '.html' in str(exc)

    def test_cache_file_is_a_folder(self, tmp_path):
        """A folder given as cache_file is rejected up front."""
        checker = salted.Salted()
        checker.cache_file = tmp_path
        self._assert_fails_early(
            checker, self._site(tmp_path), err.InvalidSettingError)

    def test_missing_template(self, tmp_path):
        """A template that is not there is found out before checking."""
        templates = tmp_path / "templates"
        templates.mkdir()
        checker = salted.Salted()
        checker.template_searchpath = templates
        checker.template_name = 'nope.jinja'
        exc = self._assert_fails_early(
            checker, self._site(tmp_path), err.InvalidSettingError)
        assert 'nope.jinja' in str(exc)

    def test_template_with_syntax_error(self, tmp_path):
        """A template that does not compile is found out before checking."""
        templates = tmp_path / "templates"
        templates.mkdir()
        (templates / "broken.jinja").write_text("{% for x in %}")
        checker = salted.Salted()
        checker.template_searchpath = templates
        checker.template_name = 'broken.jinja'
        exc = self._assert_fails_early(
            checker, self._site(tmp_path), err.InvalidSettingError)
        assert 'broken.jinja' in str(exc)

    def test_unsafe_template_name(self, tmp_path):
        """The template name check now also runs before checking."""
        templates = tmp_path / "templates"
        templates.mkdir()
        (templates / "secret.txt").write_text("SECRET")
        checker = salted.Salted()
        checker.template_searchpath = templates
        checker.template_name = 'secret.txt'
        self._assert_fails_early(
            checker, self._site(tmp_path), err.UnsafeTemplateError)

    def test_write_to_in_missing_folder(self, tmp_path):
        """The report file's folder must exist before checking starts."""
        checker = salted.Salted()
        checker.write_to = tmp_path / "no-such-folder" / "report.txt"
        exc = self._assert_fails_early(
            checker, self._site(tmp_path), err.InvalidSettingError)
        assert 'no-such-folder' in str(exc)

    def test_write_to_is_a_folder(self, tmp_path):
        """write_to must name a file, not a folder."""
        checker = salted.Salted()
        checker.write_to = tmp_path
        self._assert_fails_early(
            checker, self._site(tmp_path), err.InvalidSettingError)

    @patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock,
           return_value=200)
    def test_valid_custom_template_and_file_still_work(self, mock_head, tmp_path):
        """The early checks must not reject a working setup."""
        templates = tmp_path / "templates"
        templates.mkdir()
        (templates / "mine.jinja").write_text(
            "links: {{ statistics.num_links }}")
        report = tmp_path / "report.txt"
        checker = salted.Salted()
        checker.template_searchpath = templates
        checker.template_name = 'mine.jinja'
        checker.write_to = report
        checker.check(searchpath=self._site(tmp_path))
        assert report.read_text(encoding='utf-8') == 'links: 1'


class TestOutputsNeverReplaceInputs:
    """The report and the cache never overwrite a file salted reads.

    Both are written at the end of the run and replace whatever is at their
    path. `--write_to index.html` destroyed the document and exited 0.
    """

    DOC = "<p><a href='https://www.example.com/'>My precious document</a></p>"

    @pytest.fixture
    def site(self, tmp_path, monkeypatch):
        """A folder with one document; the CWD holds no config file."""
        monkeypatch.chdir(tmp_path)
        d = tmp_path / "site"
        d.mkdir()
        (d / "doc.html").write_text(self.DOC, encoding='utf-8')
        return d

    @staticmethod
    def _checker(tmp_path, **settings):
        checker = salted.Salted()
        checker.cache_file = tmp_path / "cache.sqlite3"
        for name, value in settings.items():
            setattr(checker, name, value)
        return checker

    @staticmethod
    def _refused(checker, searchpath, match):
        with patch('salted.url_check.UrlCheck.check_urls') as mock_check_urls:
            with pytest.raises(err.InvalidSettingError, match=match):
                checker.check(searchpath=searchpath)
        mock_check_urls.assert_not_called()

    @pytest.mark.parametrize('report_format', ['text', 'json'])
    def test_report_onto_a_checked_file(self, site, tmp_path, report_format):
        doc = site / "doc.html"
        checker = self._checker(tmp_path, report_format=report_format,
                                write_to=doc)
        self._refused(checker, site, 'one of the files to check')
        assert doc.read_text(encoding='utf-8') == self.DOC

    def test_message_names_the_way_out(self, site, tmp_path):
        checker = self._checker(tmp_path, write_to=site / "doc.html")
        self._refused(checker, site / "doc.html", 'exclude_paths')

    def test_relative_path_to_a_checked_file(self, site, tmp_path):
        """write_to relative to the CWD, the searchpath absolute."""
        checker = self._checker(tmp_path, write_to="site/doc.html")
        self._refused(checker, site, 'one of the files to check')

    @pytest.mark.skipif(sys.platform != 'win32',
                        reason='case-insensitive file system')
    def test_spelling_in_other_case(self, site, tmp_path):
        checker = self._checker(tmp_path, write_to=site / "DOC.HTML")
        self._refused(checker, site, 'one of the files to check')

    def test_hard_link_to_a_checked_file(self, site, tmp_path):
        alias = tmp_path / "alias.html"
        try:
            os.link(site / "doc.html", alias)
        except OSError:
            pytest.skip('no hard links on this file system')
        checker = self._checker(tmp_path, write_to=alias)
        self._refused(checker, site, 'one of the files to check')

    def test_report_and_cache_share_a_file(self, site, tmp_path):
        out = tmp_path / "out"
        checker = self._checker(tmp_path, report_format='json',
                                write_to=out, cache_file=out)
        self._refused(checker, site, 'both name')

    def test_report_onto_the_config_file(self, site, tmp_path):
        config = tmp_path / "salted-linkcheck.ini"
        config.write_text("[BEHAVIOR]\ntimeout = 5\n", encoding='utf-8')
        checker = self._checker(tmp_path, write_to="salted-linkcheck.ini")
        self._refused(checker, site, 'the config file in use')
        assert config.read_text(encoding='utf-8') == (
            "[BEHAVIOR]\ntimeout = 5\n")

    def test_report_onto_the_template(self, site, tmp_path):
        templates = tmp_path / "templates"
        templates.mkdir()
        (templates / "mine.jinja").write_text("{{ statistics.num_links }}")
        checker = self._checker(
            tmp_path, template_searchpath=templates,
            template_name='mine.jinja', write_to=templates / "mine.jinja")
        self._refused(checker, site, 'the report template')

    def test_cache_onto_a_checked_file(self, site, tmp_path):
        """An empty document passes the SQLite check, but not this one."""
        empty = site / "empty.html"
        empty.touch()
        checker = self._checker(tmp_path, cache_file=empty)
        self._refused(checker, site, 'Refusing to write the cache')

    def test_cache_onto_a_document(self, site, tmp_path):
        """Any file that is no SQLite database is refused as cache."""
        doc = site / "doc.html"
        checker = self._checker(tmp_path, cache_file=doc)
        self._refused(checker, site, 'not an SQLite database')
        assert doc.read_text(encoding='utf-8') == self.DOC

    def test_checked_once_even_without_files(self, site, tmp_path):
        """The JSON report of a run without files is not written either."""
        config = tmp_path / "salted-linkcheck.ini"
        config.write_text("[BEHAVIOR]\ntimeout = 5\n", encoding='utf-8')
        empty = tmp_path / "empty"
        empty.mkdir()
        checker = self._checker(tmp_path, report_format='json',
                                write_to=config)
        self._refused(checker, empty, 'the config file in use')

    @patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock,
           return_value=200)
    def test_excluded_report_may_be_replaced(self, mock_head, site,
                                             tmp_path):
        """The report of an earlier run, kept in the checked folder."""
        report = site / "report.md"
        report.write_text("old report", encoding='utf-8')
        checker = self._checker(tmp_path, write_to=report,
                                exclude_paths={str(report)})
        checker.check(searchpath=site)
        assert "old report" not in report.read_text(encoding='utf-8')
        assert (site / "doc.html").read_text(encoding='utf-8') == self.DOC

    @patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock,
           return_value=200)
    def test_report_beside_the_checked_files(self, mock_head, site,
                                             tmp_path):
        """A report in the folder, but not of a checked type, is fine."""
        report = site / "report.json"
        checker = self._checker(tmp_path, report_format='json',
                                write_to=report)
        checker.check(searchpath=site)
        checker.check(searchpath=site)
        assert report.read_text(encoding='utf-8').startswith('{')


def test_file_identity_without_a_file_number(tmp_path, monkeypatch):
    """Inode 0 proves nothing: such files are told apart by path only."""
    first = tmp_path / "a"
    second = tmp_path / "b"
    first.touch()
    second.touch()
    real_stat = pathlib.Path.stat

    def stat_without_inode(self, *args, **kwargs):
        result = real_stat(self, *args, **kwargs)
        return os.stat_result((result.st_mode, 0, *tuple(result)[2:]))
    monkeypatch.setattr(pathlib.Path, 'stat', stat_without_inode)
    assert salted_main._file_identity(first) is None
    assert salted_main._same_file(first, second) is False


@pytest.mark.parametrize('anchor, fails', [('other', True), ('intro', False)])
@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock,
       return_value=200)
def test_link_into_an_excluded_file_is_still_verified(
        mock_head, tmp_path, monkeypatch, anchor, fails):
    """Excluding a file means its own links are not checked.

    A link from a checked file into it is verified like any other, including
    its #fragment: a page linking to vendor/api.html#install should learn
    that the anchor is gone. Deliberate, so it is pinned here.
    """
    monkeypatch.chdir(tmp_path)
    site = tmp_path / "site"
    (site / "drafts").mkdir(parents=True)
    (site / "index.html").write_text(
        '<a href="drafts/page.html#intro">Draft</a>', encoding='utf-8')
    (site / "drafts" / "page.html").write_text(
        f'<p id="{anchor}"><a href="https://www.example.com/">x</a></p>',
        encoding='utf-8')
    checker = salted.Salted()
    checker.cache_file = tmp_path / "cache.sqlite3"
    checker.exclude_paths = {"site/drafts"}
    checker.raise_for_dead_links = True
    if fails:
        with pytest.raises(err.DeadLinksException):
            checker.check(searchpath=site)
    else:
        checker.check(searchpath=site)
    # The excluded page's own link was never requested.
    mock_head.assert_not_called()


@pytest.mark.parametrize('href, fails', [
    ('#intro ', False),
    ('drafts/page.html ', False),
    (' drafts/page.html#top', False),
    ('#intro%20', True),
])
def test_spaces_around_an_href_are_ignored_as_by_a_browser(
        tmp_path, monkeypatch, href, fails):
    """href="#intro " works in a browser and failed the run."""
    monkeypatch.chdir(tmp_path)
    site = tmp_path / "site"
    (site / "drafts").mkdir(parents=True)
    (site / "index.html").write_text(
        f'<a href="{href}">x</a><h1 id="intro">I</h1>', encoding='utf-8')
    (site / "drafts" / "page.html").write_text('<p>x</p>', encoding='utf-8')
    checker = salted.Salted()
    checker.cache_file = tmp_path / "cache.sqlite3"
    checker.raise_for_dead_links = True
    if fails:
        with pytest.raises(err.DeadLinksException):
            checker.check(searchpath=site)
    else:
        checker.check(searchpath=site)


def test_base_href_makes_internal_links_unverifiable(tmp_path):
    """<base href> is not supported yet: no false failure, no false pass.

    target.html exists in assets/, where the base sends the browser, but
    salted resolved it against the file's own folder and reported it dead.
    A document without <base> in the same run is still checked.
    """
    d = tmp_path / "base"
    (d / "assets").mkdir(parents=True)
    (d / "assets" / "target.html").write_text('<p>x</p>', encoding='utf-8')
    (d / "index.html").write_text(
        '<head><base href="/assets/"></head><a href="target.html">t</a>',
        encoding='utf-8')
    (d / "plain.html").write_text(
        '<a href="missing.html">gone</a>', encoding='utf-8')

    runs = []

    def capture(self, statistics, template, write_to):
        runs.append((statistics, self.generate_internal_link_list()))

    with patch('salted.report_generator.ReportGenerator.generate_report',
               capture):
        my_check = salted.Salted()
        my_check.cache_file = tmp_path / "cache.sqlite3"
        my_check.raise_for_dead_links = True
        with pytest.raises(err.DeadLinksException) as excinfo:
            my_check.check(searchpath=d)

    assert 'Found 1 dead link(s)' in str(excinfo.value)   # plain.html only
    statistics, internal_links = runs[0]
    assert statistics['num_internal_checked'] == 2
    reasons = str(internal_links)
    assert 'not checked: the document sets <base href>' in reasons
    assert 'target file does not exist' in reasons            # plain.html


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock,
       return_value=404)
def test_link_between_escaped_backticks_fails_strict_mode(mock_head,
                                                          tmp_path):
    """\\` is a literal backtick: the link between two of them is real.

    They were read as a code span, so the dead link was never requested
    and the run passed.
    """
    d = tmp_path / "escaped"
    d.mkdir()
    (d / "readme.md").write_text(
        '\\` [real](https://example.com/gone) \\`', encoding='utf-8')
    my_check = salted.Salted()
    my_check.cache_file = tmp_path / "cache.sqlite3"
    my_check.raise_for_dead_links = True
    with patch('salted.report_generator.ReportGenerator.generate_report'):
        with pytest.raises(err.DeadLinksException,
                           match=r'Found 1 dead link\(s\)'):
            my_check.check(searchpath=d / "readme.md")
    assert [call.args[0] for call in mock_head.await_args_list] == [
        'https://example.com/gone']


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock,
       return_value=404)
def test_link_in_html_comment_is_not_requested(mock_head, tmp_path):
    """A commented-out link is not rendered and cannot fail the run."""
    d = tmp_path / "comment"
    d.mkdir()
    (d / "readme.md").write_text(
        '# Title\n\n<!-- https://example.com/gone -->\n\n'
        'Text <!-- [old](https://example.com/old) --> more\n',
        encoding='utf-8')
    my_check = salted.Salted()
    my_check.cache_file = tmp_path / "cache.sqlite3"
    my_check.raise_for_dead_links = True
    with patch('salted.report_generator.ReportGenerator.generate_report'):
        my_check.check(searchpath=d / "readme.md")   # must not raise
    mock_head.assert_not_awaited()


def test_internal_link_with_semicolon_passes_strict_mode(tmp_path):
    """doc;v1.html exists: urlparse looked up 'doc' and failed the run."""
    d = tmp_path / "semicolon"
    d.mkdir()
    (d / "doc;v1.html").write_text('<p>x</p>', encoding='utf-8')
    (d / "index.html").write_text('<a href="doc;v1.html">v1</a>',
                                  encoding='utf-8')
    my_check = salted.Salted()
    my_check.cache_file = tmp_path / "cache.sqlite3"
    my_check.raise_for_dead_links = True
    with patch('salted.report_generator.ReportGenerator.generate_report'):
        my_check.check(searchpath=d / "index.html")   # must not raise


def test_internal_links_not_checked_when_disabled(tmp_path):
    """check_internal_links = False leaves internal links alone."""
    d = tmp_path / "no_internal"
    d.mkdir()
    (d / "index.html").write_text(
        "<a href='missing.html'>gone</a><a href='#nowhere'>anchor</a>",
        encoding='utf-8')

    runs = []

    def capture(self, statistics, template, write_to):
        runs.append((statistics, self.generate_internal_link_list()))

    with patch('salted.report_generator.ReportGenerator.generate_report',
               capture):
        my_check = salted.Salted()
        my_check.cache_file = tmp_path / "cache.sqlite3"
        my_check.check_internal_links = False
        my_check.raise_for_dead_links = True
        my_check.check(searchpath=d)   # would raise if they were checked

    statistics, internal_links = runs[0]
    assert statistics['num_internal_checked'] == 0
    assert internal_links is None


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock,
       return_value=200)
def test_hosts_browsers_read_differently_are_never_requested(mock_head,
                                                             tmp_path):
    """Hosts with whitespace, percent-encoding or a backslash are malformed.

    Browsers read http://%31%32%37.0.0.1/ as 127.0.0.1, and
    https://127.0.0.1\\@example.com/ connects to 127.0.0.1 too. userprovided
    3.0.0 let the first pass the SSRF guard and normalized the second to
    https://example.com/; 3.0.1 and later reject both.
    """
    d = tmp_path / "hosts"
    d.mkdir()
    (d / "index.html").write_text(
        '<a href="http://%31%32%37.0.0.1/">pct</a>'
        '<a href="https://127.0.0.1\\@example.com/">backslash</a>'
        '<a href="http://exa mple.com/">space</a>'
        '<a href="https://example.com/">fine</a>',
        encoding='utf-8')

    my_check = salted.Salted()
    my_check.cache_file = tmp_path / "cache.sqlite3"
    my_check.domain_delay = 0
    my_check.raise_for_dead_links = True
    with patch('salted.report_generator.ReportGenerator.generate_report'):
        with pytest.raises(err.DeadLinksException,
                           match=r'Found 3 malformed link\(s\)'):
            my_check.check(searchpath=d)

    requested = [call.args[0] for call in mock_head.await_args_list]
    assert requested == ['https://example.com/']


@patch('salted.url_check.UrlCheck.head_request', new_callable=AsyncMock,
       return_value=200)
def test_internal_host_spellings_of_userprovided_3_1_are_never_requested(
        mock_head, tmp_path):
    """Hosts that userprovided 3.1.0 (salted's minimum) newly catches.

    Fullwidth digits (http://１２７.0.0.1/) and http://0x/ (0.0.0.0) are
    blocked by the SSRF guard. A host ending in a number that is no IPv4
    address and a bracketed host that is no IPv6 address are malformed:
    urlparse turned http://[v1.x]/ into the host v1.x.
    """
    d = tmp_path / "hosts"
    d.mkdir()
    (d / "index.html").write_text(
        '<a href="http://１２７.0.0.1/">fullwidth</a>'
        '<a href="http://0x/">hex zero</a>'
        '<a href="http://1.2.3.999/">no ipv4</a>'
        '<a href="http://[v1.x]/">no ipv6</a>'
        '<a href="https://example.com/">fine</a>',
        encoding='utf-8')

    my_check = salted.Salted()
    my_check.cache_file = tmp_path / "cache.sqlite3"
    my_check.domain_delay = 0
    my_check.raise_for_dead_links = True
    with patch('salted.report_generator.ReportGenerator.generate_report'):
        with pytest.raises(err.DeadLinksException,
                           match=r'Found 2 malformed link\(s\)'):
            my_check.check(searchpath=d)

    requested = [call.args[0] for call in mock_head.await_args_list]
    assert requested == ['https://example.com/']
