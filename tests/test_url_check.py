#!/usr/bin/env python3

"""
Unit Tests for URL Checking functionality in SALTED
Focuses on testing previously untested components with mocking.
"""

import asyncio
import ssl
from unittest.mock import AsyncMock, MagicMock, patch

import aiodns
import aiohttp
import pytest
from aiohttp import ClientResponse

from salted import database_io, memory_instance, url_check


@pytest.fixture
def mock_db():
    """Create a mock database for testing."""
    mock_db = MagicMock(spec=database_io.DatabaseIO)
    return mock_db


@pytest.fixture
def url_checker(mock_db):
    """Create a UrlCheck instance with mocked database."""
    return url_check.UrlCheck(
        user_agent="test-agent/1.0",
        db=mock_db,
        workers='automatic',
        timeout_sec=10,
        ignore_urls={"https://ignored.com"}
    )


class TestHeadRequestFallback:
    """HEAD is tried first; GET confirms answers HEAD may get wrong."""

    @pytest.mark.asyncio
    async def test_head_request_success(self, url_checker):
        """Test successful HEAD request (no fallback needed)."""
        mock_response = AsyncMock(spec=ClientResponse)
        mock_response.status = 200

        with patch.object(url_checker, 'session') as mock_session:
            mock_session.head.return_value.__aenter__.return_value = mock_response

            status = await url_checker.head_request("https://example.com")

            assert status == 200
            mock_session.head.assert_called_once()
            mock_session.get.assert_not_called()  # No fallback needed

    @staticmethod
    async def _request(checker, head, get):
        """Return the result of head_request and the mocked session."""
        with patch.object(checker, 'session') as session:
            session.head.return_value.__aenter__.return_value = _response(head)
            if isinstance(get, Exception):
                session.get.return_value.__aenter__.side_effect = get
            else:
                session.get.return_value.__aenter__.return_value = _response(get)
            return await checker.head_request('https://example.com/'), session

    @pytest.mark.asyncio
    @pytest.mark.parametrize('head', [400, 404, 405, 410, 501])
    @pytest.mark.parametrize('get', [200, 404, 503])
    async def test_get_decides(self, url_checker, head, get):
        """Some servers answer HEAD with an error although the page works."""
        status, session = await self._request(url_checker, head, get)

        assert status == get
        session.head.assert_called_once()
        session.get.assert_called_once()
        assert url_checker.cnt['neededFullRequest'] == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize('head', [301, 302, 403, 429, 500, 503])
    async def test_other_answers_are_final(self, url_checker, head):
        """403 and 429 above all: do not bother a server that blocks us."""
        status, session = await self._request(url_checker, head, 200)

        assert status == head
        session.get.assert_not_called()
        assert url_checker.cnt['neededFullRequest'] == 0

    @pytest.mark.asyncio
    async def test_unconfirmed_404_is_not_dead(self, url_checker, mock_db):
        """If GET gets no answer the link is an exception, not dead."""
        with patch.object(url_checker, 'session') as session:
            session.head.return_value.__aenter__.return_value = _response(404)
            session.get.return_value.__aenter__.side_effect = TimeoutError
            await url_checker.validate_url('https://example.com/')

        mock_db.log_error.assert_not_called()
        mock_db.log_exception.assert_called_once_with(
            'https://example.com/', 'Timeout')

    @pytest.mark.asyncio
    async def test_get_waits_for_the_domain_delay(self, url_checker):
        """HEAD and GET are two requests to the same domain."""
        calls = []
        url_checker.rate_limiter.wait_if_needed = AsyncMock(
            side_effect=lambda url: calls.append('wait'))
        with patch.object(url_checker, 'session') as session:
            session.head.side_effect = lambda *a, **k: (
                calls.append('head'), MagicMock(
                    __aenter__=AsyncMock(return_value=_response(404)),
                    __aexit__=AsyncMock(return_value=False)))[1]
            session.get.side_effect = lambda *a, **k: (
                calls.append('get'), MagicMock(
                    __aenter__=AsyncMock(return_value=_response(200)),
                    __aexit__=AsyncMock(return_value=False)))[1]
            await url_checker.validate_url('https://example.com/')

        assert calls == ['wait', 'head', 'wait', 'get']


def _response(status, location=None):
    """Build a mock response with a real headers dict."""
    response = MagicMock()
    response.status = status
    response.headers = {'Location': location} if location else {}
    return response


def _mock_get_sequence(mock_session, responses):
    """Make consecutive session.get() calls yield the given responses."""
    managers = []
    for response in responses:
        manager = MagicMock()
        manager.__aenter__ = AsyncMock(return_value=response)
        manager.__aexit__ = AsyncMock(return_value=False)
        managers.append(manager)
    mock_session.get.side_effect = managers


class TestSafeRedirects:
    """The GET fallback follows redirects with an SSRF check per hop."""

    @pytest.mark.asyncio
    async def test_redirect_chain_followed_to_final_status(self, url_checker):
        """Redirects are still followed; the final status is returned."""
        with patch.object(url_checker, 'session') as mock_session:
            _mock_get_sequence(mock_session, [
                _response(301, 'https://example.com/new'),
                _response(200),
            ])
            status = await url_checker._UrlCheck__get_with_safe_redirects(
                'https://example.com/old')
            assert status == 200
            assert mock_session.get.call_count == 2
            # Hops are requested manually, never auto-followed by aiohttp:
            for call in mock_session.get.call_args_list:
                assert call.kwargs['allow_redirects'] is False

    @pytest.mark.asyncio
    async def test_relative_redirect_resolved(self, url_checker):
        """A relative Location header is resolved against the current URL."""
        with patch.object(url_checker, 'session') as mock_session:
            _mock_get_sequence(mock_session, [
                _response(302, '/new'),
                _response(200),
            ])
            await url_checker._UrlCheck__get_with_safe_redirects(
                'https://example.com/old')
            second_call_url = mock_session.get.call_args_list[1].args[0]
            assert second_call_url == 'https://example.com/new'

    @pytest.mark.asyncio
    async def test_redirect_to_private_target_blocked(self, url_checker):
        """A redirect into private/internal address space must be blocked."""
        with patch.object(url_checker, 'session') as mock_session:
            _mock_get_sequence(mock_session, [
                _response(302, 'http://169.254.169.254/latest/meta-data/'),
            ])
            with pytest.raises(url_check.err.RedirectBlockedException,
                               match='private/internal'):
                await url_checker._UrlCheck__get_with_safe_redirects(
                    'https://example.com/')
            # The blocked target must never be requested.
            assert mock_session.get.call_count == 1

    @pytest.mark.asyncio
    async def test_redirect_to_non_http_scheme_blocked(self, url_checker):
        """A redirect to a non-HTTP scheme must be blocked."""
        with patch.object(url_checker, 'session') as mock_session:
            _mock_get_sequence(mock_session, [
                _response(302, 'file:///etc/passwd'),
            ])
            with pytest.raises(url_check.err.RedirectBlockedException,
                               match='scheme'):
                await url_checker._UrlCheck__get_with_safe_redirects(
                    'https://example.com/')
            assert mock_session.get.call_count == 1

    @pytest.mark.asyncio
    async def test_too_many_redirects_raises(self, url_checker):
        """A chain longer than MAX_REDIRECTS raises instead of looping."""
        with patch.object(url_checker, 'session') as mock_session:
            _mock_get_sequence(mock_session, [
                _response(301, f'https://example.com/{i}') for i in range(5)
            ])
            with pytest.raises(url_check.err.TooManyRedirectsException):
                await url_checker._UrlCheck__get_with_safe_redirects(
                    'https://example.com/')
            assert mock_session.get.call_count == url_check.UrlCheck.MAX_REDIRECTS + 1

    @pytest.mark.asyncio
    async def test_redirect_without_location_returns_status(self, url_checker):
        """A redirect without a Location header reports its own status."""
        with patch.object(url_checker, 'session') as mock_session:
            _mock_get_sequence(mock_session, [_response(301)])
            status = await url_checker._UrlCheck__get_with_safe_redirects(
                'https://example.com/')
            assert status == 301

    @pytest.mark.asyncio
    async def test_blocked_redirect_logged_as_exception(self, url_checker, mock_db):
        """validate_url reports a blocked redirect in the database."""
        with patch.object(
                url_checker, 'head_request',
                side_effect=url_check.err.RedirectBlockedException(
                    'Blocked: redirect to private/internal target')):
            await url_checker.validate_url('https://example.com/')
            mock_db.log_exception.assert_called_with(
                'https://example.com/',
                'Blocked: redirect to private/internal target')

    @pytest.mark.asyncio
    async def test_too_many_redirects_logged_as_exception(self, url_checker, mock_db):
        """validate_url reports an overlong redirect chain in the database."""
        with patch.object(
                url_checker, 'head_request',
                side_effect=url_check.err.TooManyRedirectsException()):
            await url_checker.validate_url('https://example.com/')
            mock_db.log_exception.assert_called_with(
                'https://example.com/', 'Too many redirects')


class TestValidateUrlStatusCodes:
    """Test HTTP status code categorization and database logging."""

    @pytest.mark.asyncio
    async def test_validate_url_success_codes(self, url_checker, mock_db):
        """Test successful response codes (200, 302, 303, 307)."""
        test_cases = [
            (200, "OK"),
            (302, "Found"),
            (303, "See Other"),
            (307, "Temporary Redirect")
        ]

        for status_code, _description in test_cases:
            with patch.object(url_checker, 'head_request', return_value=status_code):
                await url_checker.validate_url("https://example.com")

                mock_db.log_url_is_fine.assert_called_with("https://example.com")
                assert url_checker.cnt['fine'] > 0
                mock_db.reset_mock()

    @pytest.mark.asyncio
    async def test_validate_url_permanent_redirects(self, url_checker, mock_db):
        """Test permanent redirect codes (301, 308)."""
        test_cases = [
            (301, "Moved Permanently"),
            (308, "Permanent Redirect")
        ]

        for status_code, _description in test_cases:
            with patch.object(url_checker, 'head_request', return_value=status_code):
                await url_checker.validate_url("https://moved.com")

                mock_db.log_redirect.assert_called_with("https://moved.com", status_code)
                mock_db.reset_mock()

    @pytest.mark.asyncio
    async def test_validate_url_client_errors(self, url_checker, mock_db):
        """Test client error codes that mean a dead link (404, 410)."""
        test_cases = [
            (404, "Not Found"),
            (410, "Gone")
        ]

        for status_code, _description in test_cases:
            with patch.object(url_checker, 'head_request', return_value=status_code):
                await url_checker.validate_url("https://broken.com")

                mock_db.log_error.assert_called_with("https://broken.com", status_code)
                mock_db.reset_mock()

    @pytest.mark.asyncio
    async def test_validate_url_forbidden_is_exception_not_error(self, url_checker, mock_db):
        """403 is inconclusive (often bot/WAF blocking), so it is logged as an
        exception rather than a hard dead-link error."""
        with patch.object(url_checker, 'head_request', return_value=403):
            await url_checker.validate_url("https://forbidden.com")

            mock_db.log_exception.assert_called_with(
                "https://forbidden.com", 'Forbidden (403) - may be bot detection')
            mock_db.log_error.assert_not_called()

    @pytest.mark.asyncio
    async def test_validate_url_rate_limit(self, url_checker, mock_db):
        """Test rate limiting (429)."""
        with patch.object(url_checker, 'head_request', return_value=429):
            await url_checker.validate_url("https://rate-limited.com")

            mock_db.log_exception.assert_called_with("https://rate-limited.com", 'Rate Limit (429)')

    @pytest.mark.asyncio
    async def test_validate_url_other_status_codes(self, url_checker, mock_db):
        """Test unknown/other status codes (500, 503, etc.)."""
        test_cases = [500, 502, 503, 999]

        for status_code in test_cases:
            with patch.object(url_checker, 'head_request', return_value=status_code):
                await url_checker.validate_url("https://server-error.com")

                mock_db.log_exception.assert_called_with(
                    "https://server-error.com",
                    f"Other ({status_code})"
                )
                mock_db.reset_mock()

    @pytest.mark.asyncio
    async def test_validate_url_ignored_urls(self, url_checker, mock_db):
        """Test that ignored URLs are skipped."""
        await url_checker.validate_url("https://ignored.com")

        assert url_checker.cnt['ignored_urls'] == 1
        assert url_checker.cnt['checked_urls'] == 0
        mock_db.log_url_is_fine.assert_not_called()


class TestNetworkExceptionHandling:
    """Test network exception scenarios."""

    @pytest.mark.asyncio
    async def test_validate_url_timeout(self, url_checker, mock_db):
        """Test timeout exception handling."""
        with patch.object(url_checker, 'head_request', side_effect=TimeoutError()):
            await url_checker.validate_url("https://slow.com")

            mock_db.log_exception.assert_called_with("https://slow.com", 'Timeout')

    @pytest.mark.asyncio
    async def test_validate_url_connection_error(self, url_checker, mock_db):
        """Test connection error (DNS failure, etc.)."""
        with patch.object(url_checker, 'head_request',
                          side_effect=aiohttp.client_exceptions.ClientConnectorError("connection", OSError())):
            await url_checker.validate_url("https://nonexistent.com")

            mock_db.log_exception.assert_called_with("https://nonexistent.com", 'Connection failed')

    @pytest.mark.asyncio
    async def test_validate_url_response_error(self, url_checker, mock_db):
        """Test malformed HTTP response."""
        with patch.object(url_checker, 'head_request',
                          side_effect=aiohttp.client_exceptions.ClientResponseError(None, None)):
            await url_checker.validate_url("https://malformed.com")

            mock_db.log_exception.assert_called_with("https://malformed.com", 'ClientResponseError')

    @pytest.mark.asyncio
    async def test_validate_url_os_error(self, url_checker, mock_db):
        """Test OS-level network error."""
        with patch.object(url_checker, 'head_request',
                          side_effect=aiohttp.client_exceptions.ClientOSError()):
            await url_checker.validate_url("https://os-error.com")

            mock_db.log_exception.assert_called_with("https://os-error.com", 'ClientOSError')

    @pytest.mark.asyncio
    async def test_validate_url_server_disconnected(self, url_checker, mock_db):
        """Test server disconnection during request."""
        with patch.object(url_checker, 'head_request',
                          side_effect=aiohttp.client_exceptions.ServerDisconnectedError()):
            await url_checker.validate_url("https://disconnects.com")

            mock_db.log_exception.assert_called_with("https://disconnects.com", 'Server disconnected')

    @pytest.mark.asyncio
    async def test_validate_url_unexpected_exception(self, url_checker, mock_db):
        """Unexpected exceptions are logged AND recorded so the URL still
        appears in the report instead of silently vanishing."""
        with patch.object(url_checker, 'head_request', side_effect=ValueError("boom")):
            with patch('salted.url_check.logger.exception') as mock_log:
                await url_checker.validate_url("https://unexpected.com")

                # Logged for debugging (with a traceback) ...
                mock_log.assert_called_once()
                assert "https://unexpected.com" in str(mock_log.call_args)
                # ... and recorded in the database so it shows up in the report.
                mock_db.log_exception.assert_called_with(
                    "https://unexpected.com", 'Unexpected error (ValueError)')


class TestConnectionFailureReason:
    """The report says why there was no connection, not just that."""

    ERRORS = aiohttp.client_exceptions

    @staticmethod
    def _dns_error(code, host='gone.com'):
        """Build the error as aiohttp does: an OSError caused by aiodns."""
        error = OSError(None, 'message')
        error.__cause__ = aiodns.error.DNSError(code, 'message')
        return aiohttp.client_exceptions.ClientConnectorDNSError(
            MagicMock(host=host), error)

    def test_code_for_unknown_names(self):
        assert url_check._DNS_NAME_NOT_FOUND == aiodns.error.ARES_ENOTFOUND

    @pytest.mark.parametrize('code, reason', [
        (aiodns.error.ARES_ENOTFOUND, 'Host not found'),
        (aiodns.error.ARES_ENODATA, 'DNS lookup failed'),
        (aiodns.error.ARES_ESERVFAIL, 'DNS lookup failed'),
        (aiodns.error.ARES_ECONNREFUSED, 'DNS lookup failed'),
        (aiodns.error.ARES_ETIMEOUT, 'DNS lookup failed'),
    ])
    def test_dns(self, code, reason):
        """A DNS server that fails says nothing about the host."""
        assert url_check.connection_failure_reason(
            self._dns_error(code)) == reason

    @pytest.mark.parametrize('host, reserved', [
        ('docs.mycompany.example', True), ('EXAMPLE', True),
        ('a.invalid.', True), ('a.test', True), ('a.localhost', True),
        ('example.com', False), ('test.org', False), ('mytest', False)])
    def test_placeholders_are_not_dead_hosts(self, host, reserved):
        """These names never exist, so no domain died."""
        reason = url_check.connection_failure_reason(self._dns_error(4, host))
        assert reason == ('Placeholder host (reserved name)' if reserved
                          else database_io.HOST_NOT_FOUND_REASON)

    def test_dns_error_without_code(self):
        error = self.ERRORS.ClientConnectorDNSError(MagicMock(), OSError())
        assert url_check.connection_failure_reason(error) == 'DNS lookup failed'

    @pytest.mark.parametrize('detail, reason', [
        ('certificate has expired',
         'Certificate rejected (certificate has expired)'),
        ('', 'Certificate rejected')])
    def test_certificate(self, detail, reason):
        error = ssl.SSLCertVerificationError()
        error.verify_message = detail
        assert url_check.connection_failure_reason(
            self.ERRORS.ClientConnectorCertificateError(
                MagicMock(), error)) == reason

    @pytest.mark.parametrize('kind, os_error, reason', [
        ('ClientConnectorSSLError', ssl.SSLError(), 'TLS connection failed'),
        ('ClientConnectorError', ConnectionRefusedError(), 'Connection refused'),
        ('ClientConnectorError', OSError(), 'Connection failed'),
    ])
    def test_other_failures(self, kind, os_error, reason):
        error = getattr(self.ERRORS, kind)(MagicMock(), os_error)
        assert url_check.connection_failure_reason(error) == reason

    @pytest.mark.asyncio
    async def test_reason_is_logged(self, url_checker, mock_db):
        with patch.object(url_checker, 'head_request',
                          side_effect=self._dns_error(4)):
            await url_checker.validate_url('https://gone.example/')
        mock_db.log_exception.assert_called_once_with(
            'https://gone.example/', 'Host not found')


class TestSsrfPreflight:
    """Test that private/internal targets are blocked before network requests."""

    @pytest.mark.asyncio
    async def test_loopback_ipv4_blocked(self, url_checker, mock_db):
        """127.0.0.1 must not reach the network."""
        with patch.object(url_checker, 'head_request') as mock_req:
            await url_checker.validate_url("http://127.0.0.1/secret")
            mock_req.assert_not_called()
            mock_db.log_exception.assert_called_with(
                "http://127.0.0.1/secret", 'Blocked: private/internal target')

    @pytest.mark.asyncio
    async def test_localhost_blocked(self, url_checker, mock_db):
        """localhost must not reach the network."""
        with patch.object(url_checker, 'head_request') as mock_req:
            await url_checker.validate_url("http://localhost/admin")
            mock_req.assert_not_called()
            mock_db.log_exception.assert_called_with(
                "http://localhost/admin", 'Blocked: private/internal target')

    @pytest.mark.asyncio
    async def test_cloud_metadata_endpoint_blocked(self, url_checker, mock_db):
        """169.254.169.254 (AWS/GCP metadata) must be blocked."""
        with patch.object(url_checker, 'head_request') as mock_req:
            await url_checker.validate_url("http://169.254.169.254/latest/meta-data/")
            mock_req.assert_not_called()
            mock_db.log_exception.assert_called_with(
                "http://169.254.169.254/latest/meta-data/",
                'Blocked: private/internal target')

    @pytest.mark.asyncio
    async def test_rfc1918_private_range_blocked(self, url_checker, mock_db):
        """RFC1918 addresses (10.x, 172.16.x, 192.168.x) must be blocked."""
        private_urls = [
            "http://10.0.0.1/",
            "http://172.16.0.1/",
            "http://192.168.1.1/",
        ]
        for url in private_urls:
            mock_db.reset_mock()
            with patch.object(url_checker, 'head_request') as mock_req:
                await url_checker.validate_url(url)
                mock_req.assert_not_called()
                mock_db.log_exception.assert_called_with(
                    url, 'Blocked: private/internal target')

    @pytest.mark.asyncio
    async def test_dot_local_hostname_blocked(self, url_checker, mock_db):
        """mDNS .local hostnames must be blocked."""
        with patch.object(url_checker, 'head_request') as mock_req:
            await url_checker.validate_url("http://printer.local/")
            mock_req.assert_not_called()
            mock_db.log_exception.assert_called_with(
                "http://printer.local/", 'Blocked: private/internal target')

    @pytest.mark.asyncio
    async def test_public_url_not_blocked(self, url_checker, mock_db):
        """Public URLs must still be checked normally."""
        with patch.object(url_checker, 'head_request', return_value=200):
            await url_checker.validate_url("https://example.com/page")
            mock_db.log_url_is_fine.assert_called_with("https://example.com/page")


class TestWorkerRecommendation:
    """Test worker recommendation logic (already tested but adding edge cases)."""

    def test_recommend_workers_zero_raises(self, url_checker):
        """Zero URLs should raise ValueError."""
        with pytest.raises(ValueError):
            url_checker._UrlCheck__recommend_num_workers(0)

    def test_recommend_workers_5000_plus(self, url_checker):
        """Test our fix: 5000+ URLs should get 64 workers."""
        assert url_checker._UrlCheck__recommend_num_workers(5001) == 64
        assert url_checker._UrlCheck__recommend_num_workers(10000) == 64

    def test_recommend_workers_boundary_conditions(self, url_checker):
        """Test exact boundary conditions."""
        assert url_checker._UrlCheck__recommend_num_workers(1) == 4
        assert url_checker._UrlCheck__recommend_num_workers(24) == 4
        assert url_checker._UrlCheck__recommend_num_workers(25) == 12
        assert url_checker._UrlCheck__recommend_num_workers(99) == 12
        assert url_checker._UrlCheck__recommend_num_workers(100) == 32
        assert url_checker._UrlCheck__recommend_num_workers(5000) == 32
        assert url_checker._UrlCheck__recommend_num_workers(5001) == 64

    def test_user_set_zero_workers_raises(self, url_checker):
        """A user-set worker count of 0 must raise instead of hanging.

        Zero workers would leave the queue without consumers and the run
        would block forever on queue.join().
        """
        url_checker.num_workers = 0
        with pytest.raises(ValueError, match="num_workers"):
            url_checker._UrlCheck__recommend_num_workers(10)

    def test_user_set_negative_workers_raises(self, url_checker):
        """A user-set negative worker count must raise instead of hanging."""
        url_checker.num_workers = -4
        with pytest.raises(ValueError, match="num_workers"):
            url_checker._UrlCheck__recommend_num_workers(10)


class TestSessionManagement:
    """Test aiohttp session creation and cleanup."""

    @pytest.mark.asyncio
    async def test_create_session(self, url_checker):
        """Test session creation."""
        with patch('aiohttp.ClientSession') as mock_session_class:
            mock_session = AsyncMock()
            mock_session_class.return_value = mock_session

            await url_checker._create_session()

            assert url_checker.session == mock_session
            mock_session_class.assert_called_once()

    @pytest.mark.asyncio
    async def test_close_session(self, url_checker):
        """Test session cleanup."""
        mock_session = AsyncMock()
        url_checker.session = mock_session

        await url_checker._close_session()

        mock_session.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_close_session_none(self, url_checker):
        """Test closing when session is None (shouldn't crash)."""
        url_checker.session = None

        # Should not raise exception
        await url_checker._close_session()


class TestIgnoreDomains:
    """Test that URLs whose hostname is in ignore_domains are skipped."""

    @pytest.mark.asyncio
    async def test_url_on_ignored_domain_is_skipped(self, mock_db):
        """URL whose hostname matches ignore_domains must not be checked."""
        checker = url_check.UrlCheck(
            user_agent="test/1.0",
            db=mock_db,
            ignore_domains={"example.com"}
        )
        with patch.object(checker, 'head_request') as mock_req:
            await checker.validate_url("https://example.com/page")
            mock_req.assert_not_called()
        assert checker.cnt['ignored_domains'] == 1

    @pytest.mark.asyncio
    async def test_url_on_other_domain_is_not_skipped(self, mock_db):
        """URL on a different domain must still be checked."""
        checker = url_check.UrlCheck(
            user_agent="test/1.0",
            db=mock_db,
            ignore_domains={"example.com"}
        )
        with patch.object(checker, 'head_request', return_value=200):
            await checker.validate_url("https://other.com/page")
        assert checker.cnt['ignored_domains'] == 0

    @pytest.mark.asyncio
    async def test_subdomain_not_matched_by_parent_domain(self, mock_db):
        """Exact hostname match: sub.example.com is not ignored by example.com."""
        checker = url_check.UrlCheck(
            user_agent="test/1.0",
            db=mock_db,
            ignore_domains={"example.com"}
        )
        with patch.object(checker, 'head_request', return_value=200):
            await checker.validate_url("https://sub.example.com/page")
        assert checker.cnt['ignored_domains'] == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


class TestWithoutUserAgent:
    """Without a user agent, no User-Agent header is set by salted."""

    @pytest.mark.parametrize('user_agent', [None, ''])
    def test_no_header(self, mock_db, user_agent):
        checker = url_check.UrlCheck(user_agent=user_agent, db=mock_db,
                                     workers='automatic')
        assert checker.headers == {}


class TestQuietRun:
    """quiet=True suppresses the progress message of check_urls."""

    @pytest.mark.parametrize('quiet', [True, False])
    def test_progress_message(self, mock_db, capsys, quiet):
        mock_db.urls_to_check.return_value = [('https://example.com/',)]
        checker = url_check.UrlCheck(user_agent='x', db=mock_db,
                                     workers='automatic', quiet=quiet)
        with patch.object(url_check.UrlCheck, '_distribute_work',
                          new=AsyncMock()):
            checker.check_urls()
        captured = capsys.readouterr()
        # Progress goes to stderr: stdout carries only the report, which
        # matters when it is the JSON report a tool reads.
        assert ('1 URLs to check' in captured.err) is not quiet
        assert captured.out == ''


class TestWorkersWithoutProgressBar:
    """The workers do not depend on a progress bar being set."""

    @pytest.mark.asyncio
    async def test_items_processed_without_pbar(self, url_checker):
        processed = []

        async def record(item):
            processed.append(item)

        url_checker.pbar = None
        with patch.object(url_checker, '_process_item', side_effect=record), \
             patch.object(url_checker, '_create_session', new=AsyncMock()), \
             patch.object(url_checker, '_close_session', new=AsyncMock()):
            await url_checker._distribute_work(
                [('https://a.example/',), ('https://b.example/',)], 2)
        assert sorted(processed) == ['https://a.example/', 'https://b.example/']


class TestQueueOrder:
    """Domains take turns, so workers do not all wait for the same delay."""

    @staticmethod
    def _order(checker, urls):
        queue = asyncio.Queue()
        checker._fill_queue([(url,) for url in urls], queue)
        return [queue.get_nowait() for _ in range(queue.qsize())]

    def test_domains_take_turns(self, url_checker):
        assert self._order(url_checker, [
            'https://a.example/1', 'https://a.example/2', 'https://a.example/3',
            'https://b.example/1',
            'https://c.example/1', 'https://c.example/2',
        ]) == [
            'https://a.example/1', 'https://b.example/1', 'https://c.example/1',
            'https://a.example/2', 'https://c.example/2',
            'https://a.example/3']

    def test_subdomains_count_as_one_domain(self, url_checker):
        """They share the delay, so they must share a turn as well."""
        assert self._order(url_checker, [
            'https://a.blog.example/', 'https://b.blog.example/',
            'https://other.example/',
        ]) == [
            'https://a.blog.example/', 'https://other.example/',
            'https://b.blog.example/']

    def test_urls_without_domain_are_kept(self, url_checker):
        """No domain (empty or an error) must not lose a URL."""
        urls = ['http://.../', 'http://8.8.8.8/x', 'https://a.example/',
                'no-url']
        assert sorted(self._order(url_checker, urls)) == sorted(urls)

    def test_order_from_the_database(self, url_checker):
        """The database returns URLs grouped by host; the queue does not."""
        mem = memory_instance.MemoryInstance()
        try:
            db = database_io.DatabaseIO(mem, quiet=True)
            db.save_found_links([
                ['f.html', host, f'https://{host}/{i}', f'https://{host}/{i}', 'x']
                for host in ('a.example', 'b.example') for i in range(3)])
            mem.generate_indices()
            urls = [row[0] for row in db.urls_to_check()]
        finally:
            mem.tear_down_in_memory_db()

        order = self._order(url_checker, urls)

        assert sorted(order) == sorted(urls)
        hosts = [url.split('/')[2] for url in order]
        assert all(first != second for first, second in zip(hosts, hosts[1:]))
