#!/usr/bin/python3

"""
Smart, Asynchronous Link Tester with Database backend (SALTED)
~~~~~~~~~~~~~~~~~~~~~
Source: https://github.com/RuedigerVoigt/salted
(c) 2020-2026 Rüdiger Voigt and contributors
Released under the Apache License 2.0
"""

import configparser
import datetime
import logging
import os
import pathlib
import time
from collections import Counter
from typing import Any, Final

import compatibility
from userprovided import url as user_url
from userprovided.parameters import separated_string_to_set

from salted import (
    __version__,
    cache_reader,
    database_io,
    err,
    file_finder,
    input_handler,
    internal_link_check,
    json_report,
    memory_instance,
    parameter_rules,
    parser,
    report_generator,
    url_check,
    user_agents,
)

logger = logging.getLogger(__name__)


def _normalize_url_set(raw: set[str] | None) -> set[str]:
    """Return a set of URLs in the form UrlCheck compares links in."""
    return {url_check.comparison_form(url) for url in raw or ()}


def _file_identity(path: pathlib.Path) -> tuple[int, int] | None:
    """Return what identifies an existing file on disk, or None.

    None for a file that does not exist or cannot be inspected, and for a
    file system that reports no file number (inode 0), where equal values
    would prove nothing.
    """
    try:
        stat = path.stat()
    except OSError:
        return None
    if not stat.st_ino:
        return None
    return (stat.st_dev, stat.st_ino)


def _same_file(first: pathlib.Path, second: pathlib.Path) -> bool:
    """Tell whether two resolved paths name the same file.

    Equal paths match even if the file does not exist yet; normcase makes
    the comparison case-insensitive on Windows. Two existing files also
    match if they are one file on disk: a hard link, or a spelling that
    differs only in case on a case-insensitive file system elsewhere.
    """
    if os.path.normcase(first) == os.path.normcase(second):
        return True
    identity = _file_identity(first)
    return identity is not None and identity == _file_identity(second)


# Settings checked by the rules in parameter_rules. Values from a config file
# or the command line are checked when they arrive; attributes set in Python
# are checked when a check starts (Salted.check_parameters).
_RULED_ATTRIBUTES: Final = (
    'file_types', 'num_workers', 'timeout', 'raise_for_dead_links',
    'domain_delay', 'check_internal_links', 'max_file_size_mb',
    'dont_check_again_within_hours', 'quiet', 'report_format')

# Settings that hold a collection of entries. A plain string would be taken
# apart character by character, so it is refused.
_SET_ATTRIBUTES: Final = ('ignore_urls', 'ignore_domains', 'exclude_paths')

_ATTRIBUTE_SOURCE: Final = 'set as an attribute'

# The template of the terminal report, used unless another one is chosen.
DEFAULT_TEMPLATE_NAME: Final = 'default.cli.jinja'


class _UntrustedPath(str):
    """A path set by a config file that was merely found, not named."""


def _strip_quotes(path: str) -> str:
    """Remove quotes left around a path.

    On Windows a trailing backslash escapes the closing quote, so
    "C:\\path\\" arrives with a quote at its end.
    """
    return path.strip('"').strip("'")


class Salted:
    """Main class for the SALTED link checker.

    Creates the other objects, starts workers, collects results and
    generates the report of results.
    """
    # pylint: disable=too-few-public-methods
    # pylint: disable=too-many-arguments
    # pylint: disable=too-many-instance-attributes

    # The same value --version prints, including the pyproject.toml
    # fallback for a source checkout that is not installed.
    VERSION = __version__
    CONFIG_NAME = 'salted-linkcheck.ini'
    # Release date kept for compatibility dependency, not exposed
    RELEASE_DATE = datetime.date(2026, 12, 15)

    def __init__(self, config_path: pathlib.Path | None = None) -> None:

        compatibility.Check(
            package_name='salted',
            package_version=self.VERSION,
            release_date=self.RELEASE_DATE,
            python_version_support={
                'min_version': '3.11',
                'incompatible_versions': ['3.6', '3.7', '3.8', '3.9', '3.10'],
                'max_tested_version': '3.15'},
            nag_over_update={
                    'nag_days_after_release': 365,
                    'nag_in_hundred': 10},
            language_messages='en',
            system_support={'full': {'Linux', 'MacOS', 'Windows'}}
            )

        # #################### Application defaults ####################
        # Files
        self.searchpath: str | pathlib.Path = pathlib.Path.cwd()
        self.file_types: str = 'supported'
        self.exclude_paths: set = set()
        # Behavior
        self.num_workers: int | str = 'automatic'
        self.timeout: int = 5
        self.raise_for_dead_links = False
        self.user_agent = f"salted/{self.VERSION}"
        self.ignore_urls: set = set()
        self.ignore_domains: set = set()
        self.domain_delay: float = 0.25
        self.check_internal_links: bool = True
        self.max_file_size_mb: int = 20
        # Cache
        self.cache_file: pathlib.Path | str = 'salted-cache.sqlite3'
        self.dont_check_again_within_hours: int = 24
        # Template
        self.template_searchpath: str = (
            report_generator.DEFAULT_TEMPLATE_SEARCHPATH)
        self.template_name: str = DEFAULT_TEMPLATE_NAME
        # 'text' renders the template, 'json' writes the JSON report.
        self.report_format: str = 'text'
        self.write_to: str | pathlib.Path = 'cli'
        self.base_url: str | None = None
        self.quiet: bool = False

        # Path settings that came from an auto-discovered config file, i.e.
        # a salted-linkcheck.ini simply found in the working directory. Such
        # a file is not operator input: it can ship with the very content
        # being checked, so the paths it sets are confined to its own folder
        # (see __enforce_untrusted_path_jail). Those values are marked by
        # their type, _UntrustedPath, so that a setting the operator later
        # overrides - via a CLI option or by assigning the attribute when
        # salted is used as a library - is recognised as deliberate.
        self._untrusted_config_dir: pathlib.Path | None = None
        # The config file that was read, if any: the report and the cache
        # must never be written over it.
        self._config_file: pathlib.Path | None = None

        # If there is a configfile, overwrite defaults with those settings
        self.__parse_configfile(config_path)

        self.cnt: Counter = Counter()

    @staticmethod
    def _validate_domains(raw: set[str] | None) -> set[str]:
        """Normalize and validate domain entries, returning only valid hostnames.

        Accepts plain hostnames (e.g. 'example.com') or full URLs
        (e.g. 'https://example.com/path') — extract_domain normalizes both
        to bare hostnames. Entries that cannot be parsed are logged as
        warnings and dropped.
        """
        if not raw:
            return set()
        valid: set[str] = set()
        for entry in raw:
            entry = entry.strip()
            if not entry:
                continue
            try:
                url_to_parse = entry if '://' in entry else f'https://{entry}'
                domain = user_url.extract_domain(url_to_parse)
                valid.add(domain)
            except ValueError:
                logger.warning("'%s' is not a valid domain — ignored.", entry)
        return valid

    def _from_config(self,
                     section: configparser.SectionProxy,
                     key: str,
                     target: pathlib.Path) -> Any:
        """Read a value from a config file section and validate it.

        Validation uses the central rules in parameter_rules, so the same
        checks apply to a value no matter whether it was set on the command
        line or in a config file.

        Args:
            section: The config file section to read from.
            key: The option name, which is also the attribute name.
            target: Path to the config file, used in error messages.

        Returns:
            The validated value, or the current default if the key is absent.

        Raises:
            err.ConfigFileError: If the value violates the parameter rules.
        """
        raw = section.get(key)
        if raw is None:
            return getattr(self, key)
        try:
            return parameter_rules.validate(
                key, raw, f"in config file {target}")
        except ValueError as exc:
            logger.error(str(exc))
            raise err.ConfigFileError(str(exc)) from exc

    def __adopt_path_setting(self,
                             section: configparser.SectionProxy,
                             key: str,
                             autodiscovered: bool) -> Any:
        """Read a path-valued option, noting whether its source is trusted.

        Args:
            section: The config file section to read from.
            key: The option name, which is also the attribute name.
            autodiscovered: True if the config file was merely found in the
                working directory rather than named by the operator.

        Returns:
            The configured value, or the current default if the key is absent.
        """
        raw = section.get(key)
        if raw is None:
            return getattr(self, key)
        if autodiscovered:
            return _UntrustedPath(raw)
        return raw

    def __enforce_untrusted_path_jail(self) -> None:
        """Confine paths from an auto-discovered config to its own folder.

        A `salted-linkcheck.ini` that is merely present in the working
        directory may ship with the content being checked. Left unchecked it
        can point `template_searchpath` at any readable directory (whose
        files Jinja2 renders into the report verbatim), and `write_to` or
        `cache_file` at any writable location. Both are confined here to the
        folder holding the config file, so such a file can only reach what
        the operator already exposed to salted.

        `searchpath` is confined as well, but in check(): it is an argument
        there, so the value in the config file may not be used at all.

        Raises:
            err.ConfigFileError: If a noted setting resolves outside the
                folder containing the config file.
        """
        for name in ('cache_file', 'template_searchpath', 'write_to'):
            value = getattr(self, name)
            # 'cli' is a sentinel meaning stdout, not a filesystem path.
            if name == 'write_to' and str(value) == 'cli':
                continue
            self.__confine_to_config_folder(name, value)

    def __confine_to_config_folder(self,
                                   name: str,
                                   value: str | pathlib.Path) -> None:
        """Refuse a path from an auto-discovered config outside its folder.

        Any other value was chosen by the operator - on the command line,
        by assigning the attribute, or as the argument of check() - and is
        left alone, even if it reads the same as the one in the config file.

        Args:
            name: The option name, used in error messages.
            value: The path that is about to be used.

        Raises:
            err.ConfigFileError: If the path resolves outside the folder
                containing the config file, or cannot be resolved.
        """
        jail = self._untrusted_config_dir
        if jail is None or not isinstance(value, _UntrustedPath):
            return
        # The path to check must be the one that is used. Only _run_check
        # removes quotes: '"../x"' would otherwise pass as a folder inside
        # the jail named '"..'. The other settings are used as they are.
        used = _strip_quotes(value) if name == 'searchpath' else value
        try:
            resolved = pathlib.Path(used).resolve()
        except (OSError, ValueError, RuntimeError) as exc:
            msg = (f"Cannot resolve '{name}' from the config file in "
                   f"{jail}: {value}")
            logger.error(msg)
            raise err.ConfigFileError(msg) from exc
        if not resolved.is_relative_to(jail):
            msg = (
                f"Refusing '{name} = {value}' from the config file found "
                f"in {jail}: it points outside that folder ({resolved}). "
                'A configuration file that was not named explicitly may '
                'only reference paths inside its own directory. Pass '
                '--config to use it deliberately, or set the value on '
                'the command line.')
            logger.error(msg)
            raise err.ConfigFileError(msg)

    def __find_configfile(self,
                          config_path: pathlib.Path | None) -> pathlib.Path | None:
        """Return the config file to read, or None to use the defaults.

        Args:
            config_path: Explicit path to a config file, or None to look for
                CONFIG_NAME in the current working directory.

        Raises:
            err.ConfigFileError: If the explicitly named file is missing.
        """
        if config_path is not None:
            # The user explicitly asked for this file. Any problem using it
            # must stop salted with a clear message rather than silently
            # falling back to defaults.
            config_path = pathlib.Path(config_path)
            if not config_path.is_file():
                msg = (f"Config file not found: {config_path} - check the path "
                       "passed via --config (or config_path).")
                logger.error(msg)
                raise err.ConfigFileError(msg)
            return config_path

        # No explicit path: look for the default in the working directory.
        # Its absence is fine — fall back to defaults.
        default = pathlib.Path(self.CONFIG_NAME)
        if not default.is_file():
            logger.info('No configfile found. Using defaults.')
            return None
        return default

    @staticmethod
    def __read_configfile(target: pathlib.Path) -> configparser.ConfigParser:
        """Read a config file and check that it has only known sections.

        Args:
            target: Path to the config file.

        Raises:
            err.ConfigFileError: If the file cannot be read, is not valid
                INI, or contains an unknown section.
        """
        # No interpolation: values are URLs and paths, in which '%' is a
        # plain character (https://example.com/a%20b), not a reference.
        cfg = configparser.ConfigParser(interpolation=None)

        # Read the file ourselves: ConfigParser.read() silently ignores files
        # it cannot open, so reading the text here lets a permission problem or
        # a non-UTF-8 file surface with a clear message instead of being lost.
        # 'utf-8-sig' rather than 'utf-8': it drops a leading byte-order mark
        # and is identical to plain utf-8 when there is none. Windows editors
        # (Notepad, Visual Studio, PowerShell 5.1) write that BOM by default,
        # and plain utf-8 keeps it in the string - where configparser sees a
        # first line that does not begin with '[' and rejects a perfectly
        # valid file as 'not valid INI'.
        try:
            config_text = target.read_text(encoding='utf-8-sig')
        except (OSError, UnicodeDecodeError) as exc:
            msg = f"Config file could not be read: {target} - {exc}"
            logger.error(msg)
            raise err.ConfigFileError(msg) from exc

        try:
            cfg.read_string(config_text, source=str(target))
        except configparser.Error as exc:
            msg = f"Config file is corrupted (not valid INI): {target} - {exc}"
            logger.error(msg)
            raise err.ConfigFileError(msg) from exc

        for section in cfg.sections():
            if section not in {'BEHAVIOR', 'CACHE', 'FILES', 'TEMPLATE'}:
                msg = (f"Config file contains unknown section '{section}': "
                       f"{target} - allowed sections are BEHAVIOR, CACHE, "
                       "FILES, TEMPLATE.")
                logger.error(msg)
                raise err.ConfigFileError(msg)
        return cfg

    def __parse_configfile(self, config_path: pathlib.Path | None = None) -> None:
        """Parse configuration file and overwrite defaults with its settings.

        Reads the config file (if present) and overwrites default values with
        configured values. If a specific parameter is not set in the config,
        falls back to the application default. Config file settings can be
        overwritten through CLI parameters.

        Args:
            config_path: Explicit path to a config file. If None, looks for
                CONFIG_NAME in the current working directory.

        Raises:
            err.ConfigFileError: If an explicitly provided config file is
                missing, cannot be read (e.g. a permission error), or is
                corrupted; or if any config file that is found contains an
                unknown section or is not valid INI. A missing default config
                file (none provided, none in the working directory) is not an
                error — defaults are used.
        """
        target = self.__find_configfile(config_path)
        if target is None:
            return
        cfg = self.__read_configfile(target)

        self._config_file = target.resolve()

        # A config file the operator named with --config is trusted input.
        # One merely found in the working directory is not: it can belong to
        # the checked content, so the paths it sets are confined later by
        # __enforce_untrusted_path_jail.
        autodiscovered = config_path is None
        if autodiscovered:
            self._untrusted_config_dir = target.resolve().parent

        if 'BEHAVIOR' in cfg.sections():
            behavior = cfg['BEHAVIOR']
            self.num_workers = self._from_config(behavior, 'num_workers', target)
            self.timeout = self._from_config(behavior, 'timeout', target)
            self.raise_for_dead_links = self._from_config(
                behavior, 'raise_for_dead_links', target)
            self.user_agent = user_agents.resolve_user_agent(
                behavior.get('user_agent', self.user_agent))
            self.domain_delay = self._from_config(behavior, 'domain_delay', target)
            parsed_ignores = separated_string_to_set(behavior.get('ignore_urls'))
            if parsed_ignores is not None:
                self.ignore_urls = parsed_ignores
            parsed_domains = separated_string_to_set(behavior.get('ignore_domains'))
            if parsed_domains is not None:
                self.ignore_domains = self._validate_domains(parsed_domains)
            self.check_internal_links = self._from_config(
                behavior, 'check_internal_links', target)
            self.max_file_size_mb = self._from_config(
                behavior, 'max_file_size_mb', target)
        if 'CACHE' in cfg.sections():
            cache = cfg['CACHE']
            self.cache_file = self.__adopt_path_setting(
                cache, 'cache_file', autodiscovered)
            self.dont_check_again_within_hours = self._from_config(
                cache, 'dont_check_again_within_hours', target)
        if 'FILES' in cfg.sections():
            self.__parse_files_section(cfg['FILES'], target, autodiscovered)
        if 'TEMPLATE' in cfg.sections():
            template = cfg['TEMPLATE']
            self.template_searchpath = self.__adopt_path_setting(
                template, 'template_searchpath', autodiscovered)
            self.template_name = template.get(
                'template_name', self.template_name)
            self.report_format = self._from_config(
                template, 'report_format', target)
            self.write_to = self.__adopt_path_setting(
                template, 'write_to', autodiscovered)
            self.base_url = template.get('base_url', self.base_url)

    def __parse_files_section(self,
                              files: configparser.SectionProxy,
                              target: pathlib.Path,
                              autodiscovered: bool) -> None:
        """Apply the [FILES] section of a config file.

        Args:
            files: The [FILES] section.
            target: Path to the config file, used in error messages.
            autodiscovered: True if the config file was merely found.

        Raises:
            err.ConfigFileError: If a value violates the parameter rules.
        """
        self.searchpath = self.__adopt_path_setting(
            files, 'searchpath', autodiscovered)
        self.file_types = self._from_config(files, 'file_types', target)
        # No path jail for the exclusions (unlike the settings handled by
        # __adopt_path_setting): they can only ever *reduce* what salted
        # reads, so even a config file shipped with the checked content
        # cannot use them to reach anything new.
        parsed_exclusions = file_finder.separated_paths_to_set(
            files.get('exclude_paths'))
        if parsed_exclusions is not None:
            self.exclude_paths = parsed_exclusions

    def __validate_attributes(self) -> None:
        """Apply the parameter rules to settings set as attributes.

        Values from a config file or the command line already passed these
        rules on arrival. Attributes set in Python did not, so a typo such
        as file_types = 'htlm' checked every file type, the string 'False'
        counted as true, and timeout = 0 switched the timeout off. Running
        the rules again is harmless: they return valid values unchanged.

        Raises:
            err.InvalidSettingError: If a setting violates the rules.
        """
        for name in _RULED_ATTRIBUTES:
            try:
                setattr(self, name, parameter_rules.validate(
                    name, getattr(self, name), _ATTRIBUTE_SOURCE))
            except ValueError as exc:
                raise err.InvalidSettingError(str(exc)) from exc
        for name in _SET_ATTRIBUTES:
            entries = getattr(self, name)
            # Only exclude_paths holds paths; the others hold strings.
            allowed: tuple = ((str, pathlib.PurePath)
                              if name == 'exclude_paths' else (str, ))
            if (not isinstance(entries, (set, frozenset, list, tuple))
                    or not all(isinstance(entry, allowed)
                               for entry in entries)):
                raise err.InvalidSettingError(
                    f"Invalid value {entries!r} for {name} "
                    f"{_ATTRIBUTE_SOURCE} - must be a set of strings, "
                    "e.g. {'first', 'second'}.")
            setattr(self, name, set(entries))
        # As for CLI and config values: a URL is reduced to its host name,
        # an entry without a valid host is dropped with a warning.
        self.ignore_domains = self._validate_domains(self.ignore_domains)

    def check_parameters(self) -> None:
        """Check the settings and apply corrections before a check starts.

        Raises:
            err.InvalidSettingError: If a setting violates the rules.
            err.ConfigFileError: If an auto-discovered config file points
                outside its own folder.
        """
        self.__validate_attributes()
        # Now the params are fixed => Apply corrections and checks
        # base_url is optional. A config file or CLI may pass the literal
        # string "None" (or an empty value) for it — treat those as unset so
        # path rewriting stays off and paths are shown relative instead.
        if isinstance(self.base_url, str) and self.base_url.strip().lower() in ('', 'none'):
            self.base_url = None
        if self.base_url:
            self.base_url = self.base_url.rstrip('/')
        # The JSON report is not rendered from a template. A template that
        # was chosen anyway would silently do nothing, so the combination is
        # refused rather than one of the two ignored.
        if self.report_format == 'json' and (
                self.template_name != DEFAULT_TEMPLATE_NAME
                or str(self.template_searchpath)
                != report_generator.DEFAULT_TEMPLATE_SEARCHPATH):
            raise err.InvalidSettingError(
                "report_format 'json' writes the JSON report, which uses no "
                'template: remove template_name and template_searchpath, or '
                "set report_format to 'text'.")
        # Applied once the CLI has had its say, so an explicit option can
        # still override a value an auto-discovered config file supplied.
        self.__enforce_untrusted_path_jail()

    def check(self,
              searchpath: str | pathlib.Path) -> None:
        """Check all links and DOIs found in files.

        Validates all links and DOIs found in a specific file or in all supported
        files within the provided folder and its subfolders.

        Args:
            searchpath: Path to a file or folder to check for links.

        Raises:
            err.SearchpathNotFoundError: If searchpath does not exist.
            err.InvalidSettingError: If a setting names something that
                cannot be used (see there). Raised before any link is
                checked.
            err.UnsafeTemplateError: If the report template is refused.
            err.ConfigFileError: If an auto-discovered config file points
                outside its own folder.
            err.MissingOptionalDependencyError: If a single .bib file was
                named but pybtex is not installed.
            err.DeadLinksException: If raise_for_dead_links is set and the
                run found dead links or unreadable files.
        """
        start_time = time.monotonic()
        self.check_parameters()
        self.__confine_to_config_folder('searchpath', searchpath)
        parser.log_html_backend()

        # check might be reused with the same salted object. Therefore
        # the in memory database has to initialized here instead of on
        # a higher level.
        mem_instance = memory_instance.MemoryInstance()
        try:
            self._run_check(mem_instance, searchpath, start_time)
        finally:
            # Guarantee the in-memory SQLite connection is closed on every
            # exit path (early return, DeadLinksException, or an unexpected
            # error), preventing a leaked connection / ResourceWarning.
            mem_instance.tear_down_in_memory_db()

    def _select_files(self,
                      path: pathlib.Path,
                      filesearch: file_finder.FileFinder,
                      suffixes: set | None) -> list[pathlib.Path]:
        """Determine which files to check, honoring both filters.

        The filters are file_types and exclude_paths. Both also apply to a
        single file.

        Args:
            path: The resolved searchpath: either a folder or a single file.
            filesearch: The file finder used to search and to match exclusions.
            suffixes: File suffixes to look for, or None for the defaults.

        Returns:
            The files to check. An empty list means there is nothing to do:
            the reason is logged here, and the caller does not treat it as
            an error.

        Raises:
            err.InvalidSettingError: If a single file was named whose format
                is not supported.
        """
        excluded_paths = filesearch.resolve_exclusions(self.exclude_paths)

        if path.is_dir():
            logger.info('Base folder: %s', path)
            found = filesearch.find_files_by_extensions(
                path, suffixes=suffixes, exclude=excluded_paths)
            if not found and not filesearch.links_outside:
                logger.warning(
                    'No supported files in this folder or its subfolders.')
            return found

        if path.is_file() and filesearch.is_supported_format(path):
            # A file named directly with -i may be excluded as well. Honor
            # that instead of checking it anyway: the empty list ends in the
            # "nothing to check" path the caller already has for a folder
            # without supported files.
            if filesearch.is_excluded(path, excluded_paths):
                logger.warning(
                    'The file to check (%s) is on the exclusion list: '
                    'nothing to check.', path)
                return []
            if suffixes and path.suffix.lower() not in suffixes:
                logger.warning(
                    "The file to check (%s) is not covered by file_types = "
                    "'%s': nothing to check.", path, self.file_types)
                return []
            return [path]

        supported = ', '.join(sorted(filesearch.SUPPORTED_SUFFIX))
        raise err.InvalidSettingError(
            f"File format of {path} not supported (supported: {supported}).")

    @staticmethod
    def _log_links_outside(db: database_io.DatabaseIO,
                           links: list[pathlib.Path]) -> None:
        """Log symbolic links out of the checked folder as unread files.

        Args:
            db: The database of the run.
            links: The links FileFinder left out (links_outside).
        """
        for link in links:
            db.log_file_access_error(
                database_io.storable_path(link),
                file_finder.LINK_OUTSIDE_REASON)

    def _refuse_overwriting_inputs(
            self,
            files_to_check: list[pathlib.Path],
            cache_path: pathlib.Path | None,
            template_file: pathlib.Path | None) -> None:
        """Refuse a report or cache path that would overwrite what salted reads.

        Both are written at the end of the run and replace whatever file is
        at their path. A mistyped or mixed-up path (`--write_to index.html`)
        would destroy a document without a warning. Two paths count as one
        file if they are equal once resolved (on Windows regardless of case)
        or, for files that exist, if they are the same file on disk, which
        also catches a hard link.

        Args:
            files_to_check: The resolved files the run reads.
            cache_path: The resolved cache file, or None without a cache.
            template_file: The report template, or None for a JSON report.

        Raises:
            err.InvalidSettingError: If the report and the cache share a
                file, or either is one of the files to check, the config
                file in use or the report template.
        """
        report_path = (None if self.write_to == 'cli'
                       else pathlib.Path(self.write_to).resolve())
        if (report_path is not None and cache_path is not None
                and _same_file(report_path, cache_path)):
            raise err.InvalidSettingError(
                f'write_to and cache_file both name {report_path}: the cache '
                'would replace the report. Give them different paths.')

        protected: list[tuple[pathlib.Path, str]] = []
        if self._config_file is not None:
            protected.append((self._config_file, 'the config file in use'))
        if template_file is not None:
            protected.append((template_file, 'the report template'))
        protected.extend(
            (file, 'one of the files to check') for file in files_to_check)

        for output, setting in ((report_path, 'write_to'),
                                (cache_path, 'cache_file')):
            if output is None:
                continue
            for target, role in protected:
                if not _same_file(output, target):
                    continue
                what = 'the report' if setting == 'write_to' else 'the cache'
                if setting == 'write_to' and role == 'one of the files to check':
                    fix = ('Write the report elsewhere, or add the file to '
                           'exclude_paths if it is the report of an earlier '
                           'run.')
                else:
                    fix = f'Choose another path for {setting}.'
                raise err.InvalidSettingError(
                    f'Refusing to write {what} to {output}: that file is '
                    f'{role}, and {what} would replace it. {fix}')

    def _run_check(self,
                   mem_instance: memory_instance.MemoryInstance,
                   searchpath: str | pathlib.Path,
                   start_time: float) -> None:
        """Run the link and DOI checks against an already-open in-memory DB.

        Separated from check() so the caller can guarantee teardown of the
        in-memory database via try/finally, regardless of how this returns
        (normal completion, early return, or a raised exception).

        Args:
            mem_instance: The open in-memory database instance.
            searchpath: Path to a file or folder to check for links.
            start_time: Monotonic start timestamp, for runtime statistics.
        """
        if isinstance(searchpath, str):
            searchpath = _strip_quotes(searchpath)

        # Expand path as otherwise a relative path will not be rewritten
        # in output:
        path = pathlib.Path(searchpath).resolve()

        if not path.exists():
            raise err.SearchpathNotFoundError(
                f"File or folder to check ({path}) does not exist.")

        db = database_io.DatabaseIO(mem_instance, quiet=self.quiet)

        # Validates the cache file path on creation.
        cache_handler = cache_reader.CacheReader(
            mem_instance,
            self.dont_check_again_within_hours,
            self.cache_file)

        # The report is rendered and written only after every link was
        # checked. A mistyped template name or an output folder that does
        # not exist would otherwise surface after the whole run, throwing
        # its results away - so both are tried here, before any request.
        report_template = {
            'searchpath': self.template_searchpath,
            'name': self.template_name,
            'foldername_to_replace': str(path),
            'base_url': self.base_url}
        template_file = None
        if self.report_format == 'json':
            report_generator.ReportGenerator.check_write_to(self.write_to)
        else:
            template_file = (
                report_generator.ReportGenerator.check_report_settings(
                    report_template, self.write_to))

        cache_handler.load_disk_cache()

        filesearch = file_finder.FileFinder()

        # Internal links are resolved against the checked folder, which
        # also acts as a security boundary: targets resolving outside it
        # are never probed on disk. For a single file, its parent folder
        # is the boundary.
        internal_checker = None
        if self.check_internal_links:
            internal_checker = internal_link_check.InternalLinkCheck(
                root=path if path.is_dir() else path.parent,
                max_file_size_mb=self.max_file_size_mb)

        file_io = input_handler.InputHandler(
            db,
            quiet=self.quiet,
            max_file_size_mb=self.max_file_size_mb,
            internal_checker=internal_checker)

        FILE_TYPE_SUFFIXES = {
            'html': {'.htm', '.html'},
            'tex': {'.tex', '.bib'},
            'markdown': {'.md'},
            'txt': {'.txt'},
        }
        suffixes = FILE_TYPE_SUFFIXES.get(self.file_types)  # None for 'supported'

        files_to_check = self._select_files(path, filesearch, suffixes)

        # Before anything is written, including the JSON report of a run
        # without files just below.
        self._refuse_overwriting_inputs(
            files_to_check, cache_handler.cache_file_path, template_file)

        # How both reports show a stored (absolute) file path: under
        # base_url when set, otherwise relative to the checked folder (its
        # parent for a single file).
        display = json_report.PathDisplay(
            database_io.storable_path(
                path if path.is_dir() else path.parent),
            self.base_url)

        self._log_links_outside(db, filesearch.links_outside)

        # Scan and prune for both directory and single-file modes
        if not files_to_check and not filesearch.links_outside:
            # _select_files has already said why.
            # A tool reading the JSON report gets one in every run that
            # completes, even an empty one.
            if self.report_format == 'json':
                self._write_json_report(
                    mem_instance, searchpath, display,
                    {'check_internal_links': self.check_internal_links},
                    self._failure_counts(db))
            return

        # A single .bib file named with -i is an explicit request for
        # BibTeX. Reporting a file access error would bury the one thing the
        # user asked for, so this fails loudly and names the fix. It comes
        # after the check above: an excluded file needs no parser. A .bib
        # file merely found while scanning a folder is handled in
        # InputHandler, which keeps the rest of the run going.
        if (not parser.PYBTEX_AVAILABLE
                and path.is_file() and path.suffix.lower() == '.bib'):
            logger.error(parser.MISSING_PYBTEX_MSG)
            raise err.MissingOptionalDependencyError(parser.MISSING_PYBTEX_MSG)

        file_io.scan_files(files_to_check)
        mem_instance.generate_indices()
        num_distinct = db.count_distinct_urls()
        # Counted before they leave the queue: without this, a run served
        # from the cache reports zero targets and zero fine links.
        num_cached = db.count_cached_urls()
        # doi.org links still valid in the cache confirm their DOIs, and
        # they are about to leave the queue.
        db.confirm_dois_from_links()
        db.del_links_that_can_be_skipped()

        # ##### START CHECKS #####

        # Entries match links whatever the order of the query parameters
        normalized_ignores = _normalize_url_set(self.ignore_urls)

        urls = url_check.UrlCheck(
            self.user_agent,
            db,
            self.num_workers,
            self.timeout,
            normalized_ignores,
            self.domain_delay,
            ignore_domains=self.ignore_domains,
            quiet=self.quiet)
        urls.check_urls()
        db.confirm_dois_from_links()

        # ##### END CHECKS #####

        mem_instance.generate_db_views()

        runtime_check = time.monotonic() - start_time

        # Although time.monotonic() works with fractional seconds,
        # runtime_check is falsely 0 with unit tests on Windows
        # (neither Linux, nor MacOS).
        # To avoid division by zero later on:
        runtime_check = 1 if runtime_check == 0 else runtime_check
        # TO DO: check why this happens on Windows

        statistics = {
            'timestamp': f'{datetime.datetime.now():%Y-%b-%d %H:%Mh}',
            'num_links': file_io.cnt['links_found'],
            'num_distinct': num_distinct,
            'num_cached': num_cached,
            'num_checked': urls.cnt['checked_urls'],
            'time_to_check': (round(runtime_check)),
            'checks_per_second': (
                round(urls.cnt['checked_urls'] / runtime_check, 2)),
            'num_fine': urls.cnt['fine'],
            'needed_full_request': urls.cnt['neededFullRequest'],
            'percentage_full_request': (
                round((urls.cnt['neededFullRequest'] / urls.cnt['checked_urls']) * 100, 2)
                if urls.cnt['checked_urls'] > 0 else 0
            ),
            'num_dois': db.count_dois(),
            'num_malformed_dois': db.count_malformed_dois(),
            'num_confirmed_dois': db.count_confirmed_dois(),
            'check_internal_links': self.check_internal_links,
            'num_internal_checked': (
                internal_checker.cnt['internal_checked']
                if internal_checker else 0),
            'num_internal_fine': (
                internal_checker.cnt['internal_fine']
                if internal_checker else 0),
        }
        failures = self._failure_counts(db)

        if self.report_format == 'json':
            self._write_json_report(
                mem_instance, searchpath, display, statistics, failures)
        else:
            report_generator.ReportGenerator(
                mem_instance, display=display).generate_report(
                    statistics=statistics,
                    template=report_template,
                    write_to=self.write_to)
        # Persist the cache before potentially raising: URLs validated in
        # this run must survive a DeadLinksException, otherwise a failing
        # CI run would recheck everything on the next attempt.
        cache_handler.overwrite_cache_file()
        if self.raise_for_dead_links and sum(failures.values()) > 0:
            raise err.DeadLinksException(
                self._failure_message(
                    failures['dead_links'], failures['unreadable_files'],
                    file_io.cnt['bib_files_skipped'],
                    num_hosts_not_found=failures['hosts_not_found'],
                    num_malformed=failures['malformed_links'],
                    num_malformed_dois=failures['malformed_dois']))

    @staticmethod
    def _failure_counts(db: database_io.DatabaseIO) -> dict:
        """Count every reason for which a run fails --raise_for_dead_links.

        Args:
            db: The database of the run.

        Returns:
            Count per reason, keyed by json_report.REASON_CODES.
        """
        return {
            'dead_links': db.count_errors() + db.count_internal_link_errors(),
            # A domain that is gone is at least as dead as a page that is.
            'hosts_not_found': db.count_hosts_not_found(),
            # A link without a host or with an invalid port cannot be
            # reached by any client, so it is as broken as one that yields
            # a 404.
            'malformed_links': db.count_malformed_urls(),
            # A malformed DOI cannot resolve, however it is linked.
            'malformed_dois': db.count_malformed_dois(),
            # A file that could not be read counts as a failure, not as a
            # pass: its links were never checked, and a run that listed it
            # in the report while still exiting 0 would hide dead links in
            # exactly the pipeline meant to catch them. This covers every
            # reason a file was skipped - missing, no permission, over the
            # size limit, a malformed .bib, or a .bib without pybtex.
            'unreadable_files': db.count_file_access_errors(),
        }

    def _write_json_report(self,
                           mem_instance: memory_instance.MemoryInstance,
                           searchpath: str | pathlib.Path,
                           display: json_report.PathDisplay,
                           statistics: dict,
                           failures: dict) -> None:
        """Build the JSON report of the run and write it to write_to.

        Args:
            mem_instance: The in-memory database of the run.
            searchpath: The file or folder to check, as given.
            display: How file paths are shown in the report.
            statistics: The statistics the text report would show.
            failures: The counts from _failure_counts.
        """
        report = json_report.build_report(
            mem_instance,
            version=self.VERSION,
            searchpath=database_io.storable_path(searchpath),
            statistics=json_report.statistics_from(statistics),
            failure_counts=failures,
            raise_for_dead_links=self.raise_for_dead_links,
            display=display)
        json_report.write_report(report, self.write_to)

    @staticmethod
    def _failure_message(num_dead: int,
                         num_unreadable: int,
                         num_unchecked_bib: int,
                         *,
                         num_hosts_not_found: int = 0,
                         num_malformed: int = 0,
                         num_malformed_dois: int = 0) -> str:
        """Build the message of the exception raised for a failed run.

        In a CI log the exception may be the only thing that is read, so
        it names every reason the run failed. Reporting just "Found dead
        URLs" for a run that only had unreadable files would send someone
        hunting for a broken link that does not exist.

        Args:
            num_dead: Number of dead external and internal links.
            num_unreadable: Number of files that could not be read.
            num_unchecked_bib: How many of the unreadable files are BibTeX
                files skipped for want of pybtex. Only used to append the
                install hint; these files are already part of
                num_unreadable.
            num_hosts_not_found: Number of distinct links to hosts that do
                not exist.
            num_malformed: Number of distinct links that are too malformed
                to be requested (no host, invalid port).
            num_malformed_dois: Number of distinct DOIs in BibTeX doi fields
                that fail the format check.

        Returns:
            The message for the DeadLinksException.
        """
        reasons = []
        if num_dead:
            reasons.append(f'Found {num_dead} dead link(s)')
        if num_hosts_not_found:
            reasons.append(
                f'Found {num_hosts_not_found} link(s) to hosts that do not exist')
        if num_malformed:
            reasons.append(f'Found {num_malformed} malformed link(s)')
        if num_malformed_dois:
            reasons.append(f'Found {num_malformed_dois} malformed DOI(s)')
        if num_unreadable:
            reasons.append(f'{num_unreadable} file(s) could not be checked')
        message = '. '.join(reasons) + '.'
        if num_unchecked_bib:
            message = f'{message} {parser.MISSING_PYBTEX_MSG}'
        return message


if __name__ == '__main__':
    from salted.command_line import main
    main()
