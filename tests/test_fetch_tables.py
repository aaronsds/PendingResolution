"""Run: uv run --frozen python -m pytest tests (or python tests/test_fetch_tables.py)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from research_desk.fetch import html_to_text  # noqa: E402

GOVUK_LIKE = """<html><title>Small boats</title><body>
<table>
<thead><tr>
<th>Migrants arrived</th>
<th>Boats arrived</th>
<th>Migrants prevented</th>
<th>Events prevented</th>
</tr></thead>
<tr>
<td>405</td>
<td>7</td>
<td>463</td>
<td>19</td>
</tr></table></body></html>"""


def test_table_rows_keep_headings_and_numbers():
    text = html_to_text(GOVUK_LIKE)[1]
    assert "Migrants arrived | Boats arrived | Migrants prevented | Events prevented" in text
    assert "405 | 7 | 463 | 19" in text


if __name__ == "__main__":
    test_table_rows_keep_headings_and_numbers()
    print("ok")
