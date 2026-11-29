"""t2357u: HTML-escape feature names and error text in results reports."""
from __future__ import annotations

import pandas as pd

from modules.stats.report import _esc, _table1_multiheader_html, df_to_html


def test_esc_encodes_html_specials():
    assert _esc("a <b> & c") == "a &lt;b&gt; &amp; c"
    assert "&quot;" in _esc('say "hi"')
    assert _esc(None) == ""


def test_df_to_html_escapes_feature_caption_footnote_and_id():
    df = pd.DataFrame(
        {
            "feature": ["original_shape_Sphericity <3cm & tall"],
            "OR": ["<0.01"],
        }
    )
    html = df_to_html(
        df,
        elem_id='feat"onclick="alert(1)',
        caption="Table <2> & notes",
        footnote="failed: x < y & z",
    )
    assert "<3cm" not in html
    assert "&lt;3cm" in html
    assert "&amp; tall" in html
    assert "&lt;0.01" in html
    assert "&lt;2&gt;" in html
    assert "&amp; notes" in html
    assert "&lt;y" in html or "x &lt; y" in html
    assert "&amp; z" in html
    assert 'id="feat&quot;onclick=&quot;alert(1)"' in html
    assert "<script>" not in html
    assert "<2>" not in html


def test_table1_escapes_variable_and_level_names():
    df = pd.DataFrame(
        {
            "Variable": ["size <3cm", "  high & low"],
            "Group A (n=2)": ["1 (50%)", "1 (50%)"],
            "P value": [0.1, ""],
        }
    )
    html = _table1_multiheader_html(df, None, elem_id="t1")
    assert "size &lt;3cm" in html
    assert "high &amp; low" in html
    assert "<3cm" not in html
