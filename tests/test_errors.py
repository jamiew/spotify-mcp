"""
Tests for error handling.
"""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import spotipy
from spotipy import SpotifyException

from spotify_mcp.errors import (
    SpotifyMCPError,
    SpotifyMCPErrorCode,
    _format_error,
    convert_spotify_error,
)
from spotify_mcp.spotify_api import RETRY_STATUS_CODES


class TestSpotifyErrorHandling:
    """Test Spotify API error handling."""

    def test_handle_404_error(self):
        """Test handling 404 Not Found error."""
        error = SpotifyException(404, -1, "The requested resource could not be found.")

        result = convert_spotify_error(error)

        assert isinstance(result, ValueError)
        # Generic 404 goes to UNKNOWN_ERROR which includes the original message
        assert "could not be found" in str(result).lower()

    def test_handle_401_error(self):
        """Test handling 401 Unauthorized error."""
        error = SpotifyException(401, -1, "Invalid access token")

        result = convert_spotify_error(error)

        assert isinstance(result, ValueError)
        assert "authentication" in str(result).lower()

    def test_handle_401_token_expired_error(self):
        """Test handling 401 token expired error."""
        error = SpotifyException(401, -1, "The access token expired")

        result = convert_spotify_error(error)

        assert isinstance(result, ValueError)
        assert "token" in str(result).lower()

    def test_handle_403_error(self):
        """Test handling 403 Forbidden error."""
        error = SpotifyException(403, -1, "Insufficient client scope")

        result = convert_spotify_error(error)

        assert isinstance(result, ValueError)
        assert "permission" in str(result).lower()

    def test_handle_403_premium_error(self):
        """Test handling 403 Premium required error."""
        error = SpotifyException(403, -1, "Premium required")

        result = convert_spotify_error(error)

        assert isinstance(result, ValueError)
        assert "premium" in str(result).lower()

    def test_handle_429_rate_limit_error(self):
        """Test handling 429 Rate Limit error."""
        error = SpotifyException(
            429, -1, "Rate limit exceeded", headers={"Retry-After": "60"}
        )

        result = convert_spotify_error(error)

        assert isinstance(result, ValueError)
        assert "rate limit" in str(result).lower()

    def test_gone_endpoint_is_not_a_missing_track(self):
        error = SpotifyMCPError.from_spotify_exception(
            SpotifyException(410, -1, "Gone")
        )
        assert error.code == SpotifyMCPErrorCode.API_UNAVAILABLE
        assert "changelog" in _format_error(error).lower()

    def test_handle_500_server_error(self):
        """Test handling 500 Internal Server Error."""
        error = SpotifyException(500, -1, "Internal server error")

        result = convert_spotify_error(error)

        assert isinstance(result, ValueError)
        assert "unavailable" in str(result).lower() or "api" in str(result).lower()

    def test_handle_generic_spotify_error(self):
        """Test handling generic Spotify error."""
        error = SpotifyException(418, -1, "I'm a teapot")

        result = convert_spotify_error(error)

        assert isinstance(result, ValueError)
        assert "teapot" in str(result).lower()

    def test_no_active_device_error(self):
        """Test handling device-related errors."""
        error = SpotifyException(404, -1, "No active device found")

        result = convert_spotify_error(error)

        assert isinstance(result, ValueError)
        # Could be caught by device error or 404 handling
        assert "device" in str(result).lower() or "not found" in str(result).lower()

    def test_handle_403_playback_restricted(self):
        """403 that is neither premium nor scope maps to playback restricted."""
        error = SpotifyException(403, -1, "Player command failed: restricted")

        result = convert_spotify_error(error)

        assert isinstance(result, ValueError)
        assert "restricted" in str(result).lower()

    def test_handle_404_user_not_found(self):
        """404 mentioning a user maps to USER_NOT_FOUND."""
        error = SpotifyException(404, -1, "user not found")

        result = convert_spotify_error(error)

        assert isinstance(result, ValueError)
        assert "user" in str(result).lower()

    def test_device_not_found_error(self):
        """A 'device not found' message maps to DEVICE_NOT_FOUND."""
        error = SpotifyException(400, -1, "Device not found")

        result = convert_spotify_error(error)

        assert isinstance(result, ValueError)
        assert "device" in str(result).lower()


class TestSpotifyMCPError:
    """Test SpotifyMCPError class functionality."""

    def test_from_spotify_exception_404_track(self):
        exc = SpotifyException(404, -1, "track not found")
        error = SpotifyMCPError.from_spotify_exception(exc)

        assert error.code == SpotifyMCPErrorCode.TRACK_NOT_FOUND

    def test_from_spotify_exception_404_playlist(self):
        exc = SpotifyException(404, -1, "playlist not found")
        error = SpotifyMCPError.from_spotify_exception(exc)

        assert error.code == SpotifyMCPErrorCode.PLAYLIST_NOT_FOUND

    def test_a_missing_playlist_read_through_its_tracks_route_is_a_playlist(self):
        # spotipy prefixes the request URL, which names both "playlists" and
        # "tracks"; this used to be reported as a missing track.
        exc = SpotifyException(
            404,
            -1,
            "https://api.spotify.com/v1/playlists/pl1/tracks?limit=100:\n"
            " Resource not found",
        )
        error = SpotifyMCPError.from_spotify_exception(exc)

        assert error.code == SpotifyMCPErrorCode.PLAYLIST_NOT_FOUND

    def test_exhausted_server_error_retries_are_an_outage_not_a_rate_limit(self):
        # Goes through spotipy's real retry stack: before 2.26.1 it reported every
        # exhausted retry as a 429, whatever status Spotify had returned.
        requests_seen = 0

        class Unavailable(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                nonlocal requests_seen
                requests_seen += 1
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args: object) -> None:
                pass

        with HTTPServer(("127.0.0.1", 0), Unavailable) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            client = spotipy.Spotify(
                auth="token", status_forcelist=RETRY_STATUS_CODES, backoff_factor=0
            )
            client._session.trust_env = False  # Never send loopback to a proxy.
            try:
                with pytest.raises(SpotifyException) as raised:
                    client._get(f"http://127.0.0.1:{server.server_port}/v1/me")
            finally:
                server.shutdown()

        assert requests_seen == 1 + client.status_retries
        error = SpotifyMCPError.from_spotify_exception(raised.value)
        assert error.code == SpotifyMCPErrorCode.API_UNAVAILABLE


class TestSpotifyReasonIsPreserved:
    """Clients need Spotify's reason to distinguish failures with the same status."""

    def test_reason_lands_on_the_error_and_in_the_message(self):
        exc = SpotifyException(403, -1, "Forbidden", reason="UNKNOWN")

        error = SpotifyMCPError.from_spotify_exception(exc)

        assert error.reason == "UNKNOWN"
        assert "UNKNOWN" in _format_error(error)

    def test_no_active_device_is_keyed_off_reason_not_prose(self):
        # The message says nothing about devices; only `reason` does.
        exc = SpotifyException(
            404, -1, "Player command failed", reason="NO_ACTIVE_DEVICE"
        )

        error = SpotifyMCPError.from_spotify_exception(exc)

        assert error.code is SpotifyMCPErrorCode.NO_ACTIVE_DEVICE
        assert "transfer_playback" in (error.suggestion or "")

    def test_premium_required_is_keyed_off_reason(self):
        exc = SpotifyException(403, -1, "Forbidden", reason="PREMIUM_REQUIRED")

        error = SpotifyMCPError.from_spotify_exception(exc)

        assert error.code is SpotifyMCPErrorCode.PREMIUM_REQUIRED

    def test_quota_exceeded_is_keyed_off_reason(self):
        exc = SpotifyException(429, -1, "Too many requests", reason="QUOTA_EXCEEDED")

        error = SpotifyMCPError.from_spotify_exception(exc)

        assert error.code is SpotifyMCPErrorCode.API_QUOTA_EXCEEDED

    def test_plain_rate_limit_surfaces_retry_after(self):
        exc = SpotifyException(429, -1, "rate limited", headers={"Retry-After": "7"})

        error = SpotifyMCPError.from_spotify_exception(exc)

        assert error.code is SpotifyMCPErrorCode.API_RATE_LIMITED
        assert "7" in (error.suggestion or "")
