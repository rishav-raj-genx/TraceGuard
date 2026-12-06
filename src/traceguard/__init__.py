from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from traceguard.collector import configure_tracing, record_usage, trace_span

__version__ = "0.1.0"
__all__ = ["configure_tracing", "record_usage", "trace_span"]


def __getattr__(name: str) -> object:
    if name not in __all__:
        raise AttributeError(name)
    from traceguard import collector

    if name == "configure_tracing":
        return collector.configure_tracing
    if name == "record_usage":
        return collector.record_usage
    return collector.trace_span
