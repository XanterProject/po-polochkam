import logging

from sorter.errors import ErrorLog


def test_errorlog_ring_and_order():
    el = ErrorLog(maxlen=3)
    for i in range(5):
        el.add("скан", f"m{i}", path=f"p{i}")
    items = el.items()
    assert [x["message"] for x in items] == ["m4", "m3", "m2"]  # новые первыми, старые вытеснены
    assert items[0]["source"] == "скан" and items[0]["path"] == "p4"
    assert "T" in items[0]["at"]
    el.add("применение", "x")
    assert el.items()[0]["path"] is None


def test_errorlog_logging_handler():
    el = ErrorLog()
    lg = logging.getLogger("sorter.test_errors_unit")
    h = el.handler()
    lg.addHandler(h)
    try:
        lg.warning("не берём")
        lg.error("сломалось %s", "тут")
    finally:
        lg.removeHandler(h)
    items = el.items()
    assert len(items) == 1
    assert items[0]["source"] == "сервер" and items[0]["message"] == "сломалось тут"


def test_errorlog_dedupes_and_moves_to_newest():
    el = ErrorLog(maxlen=5)
    el.add("скан", "a", "p1")
    el.add("скан", "b", "p2")
    el.add("скан", "a", "p1")
    items = el.items()
    assert [(x["message"], x["path"]) for x in items] == [("a", "p1"), ("b", "p2")]
    for _ in range(50):
        el.add("скан", "a", "p1")
    assert len(el.items()) == 2


def test_errorlog_handler_includes_exception():
    el = ErrorLog()
    lg = logging.getLogger("sorter.test_errors_exc")
    h = el.handler()
    lg.addHandler(h)
    try:
        try:
            raise ValueError("плохо")
        except ValueError:
            lg.exception("сбой")
    finally:
        lg.removeHandler(h)
    assert el.items()[0]["message"] == "сбой: ValueError: плохо"
