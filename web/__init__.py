"""
Zero-dependency Web Dashboard & Analytics API package for FlightSearch.
Built purely on Python's standard library ThreadingHTTPServer.
"""

from web.server import create_server, run_dashboard_server

__all__ = ["create_server", "run_dashboard_server"]
