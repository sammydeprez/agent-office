"""One module per source, each with

    collect(customer, position, now, known=()) -> (records, new position, meta)

It only reads. It returns everything or raises SourceError, so that after a failure the position
of the source stays where it was, unless the error has a position of its own (Slack, which keeps
what it learned). Two go on and say so in their meta: boards past a bad file ("board_problems"),
and Slack and Dev Center when their time is up, or messages cannot be read ("incomplete").
known: keys of the live items, so that a ticket or merge request
that left the queries is still followed; keys of other sources are ignored.
"""
from contextlib import contextmanager
from datetime import datetime

from pm import config
from pm.http import SourceError


@contextmanager
def reading(name):
    """Every failure inside becomes a SourceError that starts with the name of the source."""
    try:
        yield
        return
    except SourceError as e:
        failed = SourceError("%s %s" % (name, e), e.status, e.position)
    except config.ConfigError as e:
        failed = SourceError(str(e))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        failed = SourceError("%s sent an answer that cannot be read" % name)
    raise failed


def setting(customer, source, key):
    value = (customer["sources"].get(source) or {}).get(key)
    if not isinstance(value, str) or not value:
        raise SourceError("needs sources.%s.%s in customer.json" % (source, key))
    return value


def my_id(customer, source):
    """Without it nothing would be mine, and the list would be wrong without saying so."""
    value = customer["me"].get(source)
    if not value:
        raise SourceError("needs me.%s in customer.json" % source)
    return str(value)


def stamp(text):
    """Seconds since 1970 of a time such as 2026-12-28T09:30:00.000+0100."""
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%f%z").timestamp()
