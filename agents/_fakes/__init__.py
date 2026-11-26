"""Contract-compatible fakes used before W02 and W03 land."""

from .gateway import CallRecord, FakeGateway, FakeGatewayServer

__all__ = ["CallRecord", "FakeGateway", "FakeGatewayServer"]
