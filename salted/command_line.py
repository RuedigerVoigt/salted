#!/usr/bin/python3

"""
Provide a command line interface for the salted library
~~~~~~~~~~~~~~~~~~~~~
Smart, Asynchronous Link Tester with Database backend (SALTED)
Source: https://github.com/RuedigerVoigt/salted
(c) 2020-2026 Rüdiger Voigt and contributors
Released under the Apache License 2.0
"""

import argparse
import logging
import pathlib
import sys

from userprovided.parameters import separated_string_to_set

import salted
from salted import parameter_rules
from salted.err import (
    ConfigFileError,
    DeadLinksException,
    InvalidSettingError,
    MissingOptionalDependencyError,
    UnsafeTemplateError,
)
from salted.file_finder import separated_paths_to_set
from salted.user_agents import list_presets, resolve_user_agent

logger = logging.getLogger(__name__)

# ##################### CLI argument -> Salted attribute maps #####################
#
# The application defaults live in Salted.__init__ and may be changed by a
# config file. A CLI value only wins when it was actually supplied, so each
# table below maps an argparse destination to the attribute it overrides and
# the override helpers skip anything the user did not set. Adding a new plain
# option is a one-line entry here — no extra branch in the override logic.

# Assigned only when the argument is truthy. An empty/omitted value falls
# through to the config value or the built-in default.
_TRUTHY_OVERRIDES = (
    ('cache_file', 'cache_file'),
    ('template_searchpath', 'template_searchpath'),
    ('template_name', 'template_name'),
    ('write_to', 'write_to'),
    ('base_url', 'base_url'),
)

# Options checked by the central rules in parameter_rules — the same rules
# a config file value passes through. Applied whenever the argument is not
# None, so an explicit 0/False is honored; an invalid value aborts via
# parser.error() with a message naming the CLI option.
_VALIDATED_OVERRIDES = (
    'num_workers',
    'timeout',
    'dont_check_again_within_hours',
    'max_file_size_mb',
    'domain_delay',
    'raise_for_dead_links',
    'check_internal_links',
    'file_types',
    'report_format',
)


_LOG_LEVELS = ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')


def _build_arg_parser() -> argparse.ArgumentParser:
    """Build the argument parser for the salted CLI.

    Defaults are intentionally left unset on the arguments: they are already
    applied by Salted.__init__ / the config file, and the override helpers only
    touch an attribute when the matching argument was actually supplied.

    Returns:
        The configured argument parser.
    """
    parser = argparse.ArgumentParser(
        prog='salted',
        description=f"""Salted is an extremely fast link checker.
        It works with HTML, Markdown, TeX and BibTeX files.
        It checks external links and - for HTML files - internal links.
        You are using version {salted.__version__}.""",
        epilog="For more information see: https://github.com/RuedigerVoigt/salted"
    )

    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {salted.__version__}",
        help="Show the version number and exit.")

    parser.add_argument(
        "--config",
        type=pathlib.Path,
        default=None,
        help="Path to an alternative config file (default: salted-linkcheck.ini in the current directory)",
        metavar='<path>'
    )

    # Set no defaults in the arguments as they are already set:
    parser.add_argument(
        "-i", "--searchpath",
        type=pathlib.Path,
        help="File or Folder to check (default: current working directory)",
        metavar='<path>')
    parser.add_argument(
        "--file_types",
        choices=sorted(parameter_rules.FILE_TYPES),
        help=("Choose which kind of files will be checked. 'tex' "
              "includes BibTeX (.bib) files. Also applies to a single file "
              "named with -i."))

    parser.add_argument(
        "-w", "--num_workers",
        type=int,
        help="The number of workers to use in parallel (default: automatic)",
        metavar='<num>')
    parser.add_argument(
        "--timeout",
        type=int,
        help="Number of seconds to wait for an answer of a server (default: 5, minimum: 1).",
        metavar='<seconds>')
    parser.add_argument(
        "--raise_for_dead_links",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=("Raise an exception if dead links or links to hosts that do "
              "not exist are found, or if a file could not be read and its "
              "links went unchecked "
              "(default: False)."))
    presets = ', '.join(list_presets())
    parser.add_argument(
        "--user_agent",
        type=str,
        help=(f"User agent to identify itself. Use a preset ({presets}) or "
              "provide a custom string. (If nothing is set it defaults to: "
              "salted / version)"),
        metavar="<preset or custom string>"
    )
    parser.add_argument(
        "--check_internal_links",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=("Verify that internal links in HTML files (relative paths, "
              "/root-relative paths, #fragments) point to existing files "
              "within the checked folder (default: True). "
              "Use --no-check_internal_links to skip."))
    parser.add_argument(
        "--ignore_urls",
        type=str,
        help="String with URLs that will not be checked. Separate them with commas.",
        metavar="<str,str,str>"
    )
    parser.add_argument(
        "--ignore_domains",
        type=str,
        help="Comma-separated list of domain names whose URLs will not be checked (e.g. example.com,skip.org).",
        metavar="<domain,domain>"
    )
    parser.add_argument(
        "--exclude_paths",
        type=str,
        help=("Comma-separated list of files and folders that will not be scanned "
              "(e.g. drafts,build/vendor.html). Paths are taken literally - either "
              "absolute or relative to the current working directory. Wrap a path "
              "containing a comma in double quotes."),
        metavar="<path,path>"
    )
    parser.add_argument(
        "--domain_delay",
        type=float,
        help=("Minimum delay in seconds between requests to the same domain "
              "(default: 0.25). Set to 0 to disable rate limiting."),
        metavar="<seconds>"
    )
    parser.add_argument(
        "--max_file_size_mb",
        type=int,
        help="Maximum file size in MB to read. Files larger than this are skipped (default: 20).",
        metavar="<MB>"
    )

    parser.add_argument(
        "--cache_file",
        type=pathlib.Path,
        help="Path to the cache file (default: salted-cache.sqlite3 in the current working directory)",
        metavar='<path>')
    parser.add_argument(
        "--dont_check_again_within_hours",
        type=int,
        help="Number of hours an already verified URL is considered valid (default: 24).",
        metavar="<hours>")

    parser.add_argument(
        "--template_searchpath",
        type=pathlib.Path,
        help="Path to *folder* in which the template file can be found.",
        metavar='<path to folder>')
    parser.add_argument(
        "--template_name",
        type=str,
        help="Name of the template file.",
        default=None,
        metavar='<filename>')

    parser.add_argument(
        "--report_format",
        choices=sorted(parameter_rules.REPORT_FORMATS),
        help="'text' renders the report template (default); 'json' writes "
             "the versioned JSON report for tools and AI agents. With "
             "--write_to cli the JSON is the only output on stdout.")
    parser.add_argument(
        "--write_to",
        type=str,
        help="Either 'cli' to write to standard out or a path (default: cli)",
        metavar="<path>")
    parser.add_argument(
        "--base_url",
        type=str,
        help="The file system path to the checked folder is replaced with this URL in template outputs.",
        metavar='https://www.example.com')

    parser.add_argument(
        "-q", "--quiet",
        action="store_true",
        default=False,
        help=("Suppress progress messages and bars (they go to stderr). Warnings, errors "
              "and the report are still written. Useful for CI logs."))
    parser.add_argument(
        "--log_file",
        type=pathlib.Path,
        default=None,
        help="Write log messages to this file instead of stderr.",
        metavar='<path>')
    parser.add_argument(
        "--log_level",
        type=str.upper,
        choices=_LOG_LEVELS,
        default='WARNING',
        help=("Set the logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL; "
              "default: WARNING)."),
        metavar='<level>')

    return parser


def _apply_mapped_overrides(checker: 'salted.Salted',
                            args: argparse.Namespace,
                            parser: argparse.ArgumentParser) -> None:
    """Apply the table-driven CLI overrides to the checker.

    Handles the plain options described by the override maps: truthy-only
    assignments and validated assignments. The latter go through the central
    rules in parameter_rules (shared with config file values), honor an
    explicit 0/False, and abort via parser.error() on an invalid value.

    Args:
        checker: The Salted instance whose attributes are overridden.
        args: The parsed command line arguments.
        parser: The parser, used to report invalid values via parser.error().
    """
    for dest, attr in _TRUTHY_OVERRIDES:
        value = getattr(args, dest)
        if value:
            setattr(checker, attr, value)

    for dest in _VALIDATED_OVERRIDES:
        value = getattr(args, dest)
        if value is not None:
            try:
                validated = parameter_rules.validate(
                    dest, value, f"given on the command line (--{dest})")
            except ValueError as exc:
                parser.error(str(exc))
            setattr(checker, dest, validated)


def _apply_set_overrides(checker: 'salted.Salted',
                         args: argparse.Namespace) -> None:
    """Apply the CLI options that are given as a separated list.

    Each is parsed into a set. An empty or omitted value falls through to
    the config value or the built-in default.

    Args:
        checker: The Salted instance whose attributes are overridden.
        args: The parsed command line arguments.
    """
    if args.ignore_urls:
        parsed_ignores = separated_string_to_set(args.ignore_urls)
        if parsed_ignores:
            checker.ignore_urls = parsed_ignores

    if args.ignore_domains:
        parsed_domains = separated_string_to_set(args.ignore_domains)
        if parsed_domains:
            checker.ignore_domains = checker._validate_domains(parsed_domains)

    if args.exclude_paths:
        # A dedicated parser: in a path a backslash is a separator, not an
        # escape character (see salted.file_finder.separated_paths_to_set).
        parsed_exclusions = separated_paths_to_set(args.exclude_paths)
        if parsed_exclusions:
            checker.exclude_paths = parsed_exclusions


def _apply_special_overrides(checker: 'salted.Salted',
                             args: argparse.Namespace) -> None:
    """Apply the CLI overrides that need more than a plain assignment.

    These options require quote stripping, preset resolution, or parsing into
    a set, so they cannot be expressed in the override maps.

    Args:
        checker: The Salted instance whose attributes are overridden.
        args: The parsed command line arguments.
    """
    if args.searchpath:
        # Strip quotes that may be preserved due to trailing backslash escaping
        # e.g., "C:\path\" becomes "C:\path\"" on Windows
        searchpath_str = str(args.searchpath).strip('"').strip("'")
        checker.searchpath = pathlib.Path(searchpath_str)

    if args.user_agent:
        # A preset name (e.g. "chrome") resolves to a full UA string; anything
        # else is treated as a custom user agent string verbatim.
        checker.user_agent = resolve_user_agent(args.user_agent)

    _apply_set_overrides(checker, args)

    if args.quiet:
        checker.quiet = True


def _configure_logging(
    log_level: str,
    log_file: pathlib.Path | None,
) -> tuple[logging.FileHandler, int] | None:
    """Configure CLI logging according to the selected level and output target.

    When ``log_file`` is provided, attaches a UTF-8 ``FileHandler`` to the root
    logger and returns ``(handler, previous_level)`` so the caller can detach
    and close it on exit. Otherwise delegates to ``logging.basicConfig`` so
    messages go to stderr.

    Args:
        log_level: Uppercase standard logging level name.
        log_file: Optional path to write log messages to instead of stderr.

    Returns:
        A ``(handler, previous_level)`` tuple when a file handler was attached,
        or ``None`` when logging goes to stderr.
    """
    level = getattr(logging, log_level)
    log_format = '%(levelname)s: %(message)s'
    if log_file is not None:
        handler = logging.FileHandler(log_file, encoding='utf-8')
        handler.setFormatter(logging.Formatter(log_format))
        root_logger = logging.getLogger()
        previous_level = root_logger.level
        root_logger.addHandler(handler)
        root_logger.setLevel(level)
        return handler, previous_level
    logging.basicConfig(level=level, format=log_format)
    return None


def main() -> None:
    """Provide an entrypoint for the command line interface of salted.

    Parses command line arguments, overrides defaults and config file settings,
    and runs the link checker.
    """
    parser = _build_arg_parser()
    args = parser.parse_args()

    # The library itself never configures logging (see salted/__init__.py),
    # so the CLI does: warnings and errors go to stderr unless --log_file is given.
    try:
        file_logging = _configure_logging(args.log_level, args.log_file)
    except OSError as exc:
        parser.error(f"Cannot open log file '{args.log_file}': {exc}")

    try:
        logger.debug('salted called via the CLI')

        # Create the application instance after parsing so --config is known.
        # A bad config file (missing, unreadable, corrupted) is a clear, expected
        # user error: the message is already logged, so stop with a non-zero exit
        # code instead of dumping a traceback.
        try:
            checker = salted.Salted(config_path=args.config)
        except ConfigFileError:
            sys.exit(1)

        # Settings on the command line interface shall override any setting in a
        # configfile and the defaults.
        _apply_mapped_overrides(checker, args, parser)
        _apply_special_overrides(checker, args)

        # Everything caught here is an expected, actionable outcome rather than a
        # defect: a path that does not exist or a file in an unsupported format,
        # a template or output folder that cannot be used, a config file pointing
        # outside its own folder, dead links found by a CI run, or a .bib file
        # without the BibTeX extra installed. All of them are reported the way a
        # bad config file is reported - a clear message and a non-zero exit code,
        # no traceback. The exceptions still propagate for library use, which
        # never goes through main().
        try:
            checker.check(checker.searchpath)
        except MissingOptionalDependencyError:
            # The install hint was already logged where the file was rejected,
            # so repeating it here would only print the same message twice.
            sys.exit(1)
        except (InvalidSettingError, UnsafeTemplateError, ConfigFileError,
                DeadLinksException) as exc:
            logger.error(str(exc))
            sys.exit(1)
    finally:
        if file_logging is not None:
            file_handler, previous_level = file_logging
            root_logger = logging.getLogger()
            root_logger.removeHandler(file_handler)
            root_logger.setLevel(previous_level)
            file_handler.close()
